"""HTTP contract using real lifecycle storage and injected authentication only."""
import hashlib
from pathlib import Path
import shutil
import threading
from types import SimpleNamespace
import uuid

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
import pytest

from flaiwheel.knowledge_api import create_knowledge_router
from flaiwheel.knowledge_lifecycle import KnowledgeLifecycle


@pytest.fixture
def api():
    root = Path.cwd() / (".knowledge-api-test-" + uuid.uuid4().hex)
    root.mkdir()
    contexts = {}
    for name in ("one", "two"):
        docs = root / name
        docs.mkdir()
        (docs / "guide.md").write_text("---\nid: guide\nstatus: active\n---\n# Guide\nExact fact.\n")
        ctx = SimpleNamespace(merged_config=SimpleNamespace(docs_path=str(docs)),
                              index_lock=threading.Lock())
        ctx.push_calls = 0
        ctx.push_result = {"status": "ok", "files": 1, "error": None}
        def push(ctx=ctx):
            assert not ctx.index_lock.locked(), "network push must not hold index lock"
            assert KnowledgeLifecycle(ctx.merged_config.docs_path).history("guide.md")["events"]
            ctx.push_calls += 1
            if isinstance(ctx.push_result, Exception):
                raise ctx.push_result
            return ctx.push_result
        ctx.watcher = SimpleNamespace(push_pending=push)
        contexts[name] = ctx

    def auth(authorization: str | None = Header(None)):
        if authorization not in {"Bearer agent", "Bearer admin"}:
            raise HTTPException(401, "Authentication required")
        return "agent" if authorization == "Bearer agent" else "human-admin"

    def admin(authorization: str | None = Header(None)):
        if authorization != "Bearer admin":
            raise HTTPException(403, "Human admin required")
        return "human-admin"

    app = FastAPI()
    app.include_router(create_knowledge_router(SimpleNamespace(get=contexts.get), admin, auth))
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, contexts
    shutil.rmtree(root)


AGENT = {"Authorization": "Bearer agent"}
ADMIN = {"Authorization": "Bearer admin"}


def current(client, project="one"):
    response = client.get("/api/knowledge/detail", params={"project": project, "path": "guide.md"}, headers=ADMIN)
    assert response.status_code == 200, response.text
    return response.json()["document"]


def review_payload(client, **changes):
    state = current(client)
    return {"path": "guide.md", "expected_revision": state["revision"],
            "expected_review_heads": state["review_heads"],
            "decision": "verify", "reason": "Checked exact source", **changes}


def test_explicit_project_no_default_and_unknown_does_not_disclose_names(api):
    client, _ = api
    for endpoint in ("", "/catalog", "/detail", "/history"):
        assert client.get("/api/knowledge" + endpoint, params={"path": "guide.md"}, headers=AGENT).status_code == 422
    response = client.get("/api/knowledge", params={"project": "absent"}, headers=AGENT)
    assert response.status_code == 404
    assert response.json() == {"detail": "Knowledge project not found"}
    assert client.get("/api/knowledge", params={"project": " "}, headers=AGENT).status_code == 422


def test_read_and_proposal_require_auth_review_requires_separate_human_admin(api):
    client, _ = api
    assert client.get("/api/knowledge?project=one").status_code == 401
    proposal = {"path": "guide.md", "reason": "May have drifted", "evidence": "Source ABC"}
    assert client.post("/api/knowledge/proposals?project=one", json=proposal).status_code == 401
    payload = review_payload(client)
    assert client.post("/api/knowledge/reviews?project=one", json=payload, headers=AGENT).status_code == 403
    response = client.post("/api/knowledge/reviews?project=one", json=payload, headers=ADMIN)
    assert response.status_code == 201
    assert response.json()["event"]["actor"] == "human-admin"
    assert current(client)["verification"] == "verified"


@pytest.mark.parametrize("field", ["actor", "username", "principal", "confirmed"])
def test_caller_cannot_supply_review_identity(api, field):
    client, contexts = api
    payload = review_payload(client, **{field: "forged-secret-identity"})
    response = client.post("/api/knowledge/reviews?project=one", json=payload, headers=ADMIN)
    assert response.status_code == 422
    assert "forged-secret-identity" not in response.text
    assert contexts["one"].push_calls == 0


def test_detail_returns_full_plain_text_for_exact_normalized_revision(api):
    client, contexts = api
    text = "---\nid: guide\nstatus: active\n---\n<script>alert(1)</script>\n" + "Long fact " * 1000 + "\n"
    path = Path(contexts["one"].merged_config.docs_path) / "guide.md"
    path.write_bytes(text.replace("\n", "\r\n").encode())
    state = current(client)
    assert state["content"] == text
    assert state["revision"] == hashlib.sha256(state["content"].encode()).hexdigest()
    response = client.get("/api/knowledge?project=one", headers=AGENT)
    assert "Long fact" not in response.text
    assert "content" not in response.json()["documents"][0]


def test_stale_review_409_and_cannot_verify_new_content(api):
    client, contexts = api
    payload = review_payload(client)
    path = Path(contexts["one"].merged_config.docs_path) / "guide.md"
    path.write_text("# A changed fact\n")
    response = client.post("/api/knowledge/reviews?project=one", json=payload, headers=ADMIN)
    assert response.status_code == 409
    assert current(client)["verification"] == "unverified"
    assert contexts["one"].push_calls == 0


def test_proposal_persists_without_invalidation_history_and_project_isolation(api):
    client, contexts = api
    body = {"path": "guide.md", "reason": "Check source", "evidence": "Reference ABC"}
    response = client.post("/api/knowledge/proposals?project=one", json=body, headers=AGENT)
    assert response.status_code == 201
    result = response.json()
    assert result["persisted"] is True
    assert result["push"] == {"status": "ok", "files": 1, "error": None}
    state = current(client)
    assert state["lifecycle"] == "active"
    assert state["verification"] == "needs_review"
    history = client.get("/api/knowledge/history?project=one&path=guide.md", headers=AGENT).json()
    assert history["events"] == [result["event"]]
    assert current(client, "two")["verification"] == "unverified"
    assert contexts["two"].push_calls == 0


@pytest.mark.parametrize("decision,expected", [("verify", "active"), ("needs_review", "active"), ("outdated", "deprecated")])
def test_review_decisions_list_includes_inactive_and_optional_metadata(api, decision, expected):
    client, _ = api
    body = review_payload(client, decision=decision, owner="maintainer", due="2026-01-01T00:00:00Z")
    response = client.post("/api/knowledge/reviews?project=one", json=body, headers=ADMIN)
    assert response.status_code == 201
    documents = client.get("/api/knowledge?project=one", headers=AGENT).json()["documents"]
    assert len(documents) == 1
    assert documents[0]["lifecycle"] == expected
    assert documents[0]["owner"] == "maintainer"
    assert documents[0]["review_due"] is True


def test_replacement_existing_only_and_query_paths(api):
    client, contexts = api
    docs = Path(contexts["one"].merged_config.docs_path)
    (docs / "nested").mkdir()
    (docs / "nested" / "new.md").write_text("# New\n")
    body = review_payload(client, decision="outdated", replacement="nested/new.md")
    assert client.post("/api/knowledge/reviews?project=one", json=body, headers=ADMIN).status_code == 201
    assert current(client)["lifecycle"] == "superseded"
    response = client.get("/api/knowledge/detail", params={"project": "one", "path": "nested/new.md"}, headers=AGENT)
    assert response.status_code == 200
    body = review_payload(client, decision="outdated", replacement="missing.md")
    assert client.post("/api/knowledge/reviews?project=one", json=body, headers=ADMIN).status_code == 404


@pytest.mark.parametrize("path", ["../two/guide.md", "/etc/passwd", ".git/config", ".flaiwheel/reviews.md", "guide.txt", "linked.md"])
def test_confined_paths_for_all_endpoints(api, path):
    client, contexts = api
    docs = Path(contexts["one"].merged_config.docs_path)
    (docs / "linked.md").symlink_to(Path(contexts["two"].merged_config.docs_path) / "guide.md")
    for endpoint in ("detail", "history"):
        response = client.get("/api/knowledge/" + endpoint, params={"project": "one", "path": path}, headers=AGENT)
        assert response.status_code == 422
        assert str(docs) not in response.text
    body = {"path": path, "reason": "Check", "evidence": "Source"}
    assert client.post("/api/knowledge/proposals?project=one", json=body, headers=AGENT).status_code == 422
    body = review_payload(client, path=path)
    assert client.post("/api/knowledge/reviews?project=one", json=body, headers=ADMIN).status_code == 422


def test_missing_document_is_404_including_history(api):
    client, _ = api
    for endpoint in ("detail", "history"):
        assert client.get(f"/api/knowledge/{endpoint}?project=one&path=missing.md", headers=AGENT).status_code == 404
    body = {"path": "missing.md", "reason": "Check", "evidence": "Source"}
    assert client.post("/api/knowledge/proposals?project=one", json=body, headers=AGENT).status_code == 404


@pytest.mark.parametrize("changes", [{"decision": "superseded"}, {"expected_revision": "secret-revision"},
                                   {"due": "not-a-date-secret"}, {"reason": " "},
                                   {"reason": "-----BEGIN PRIVATE KEY-----\nsecret"},
                                   {"replacement": "guide.md", "decision": "outdated"}])
def test_invalid_requests_422_without_input_leaks(api, changes):
    client, _ = api
    response = client.post("/api/knowledge/reviews?project=one", json=review_payload(client, **changes), headers=ADMIN)
    assert response.status_code == 422
    assert "secret" not in response.text
    assert "PRIVATE KEY" not in response.text


@pytest.mark.parametrize("outcome,status", [({"status": "failed", "files": 1, "error": "https://token@private/repo"}, "failed"),
                                         (RuntimeError("token-secret"), "failed"),
                                         ({"status": "disabled", "files": 0}, "disabled"),
                                         ({"status": "noop", "files": 0}, "noop"),
                                         (None, "failed")])
def test_push_actual_outcome_sanitized_and_durable_review(api, outcome, status):
    client, contexts = api
    contexts["one"].push_result = outcome
    response = client.post("/api/knowledge/reviews?project=one", json=review_payload(client), headers=ADMIN)
    assert response.status_code == 201
    assert response.json()["push"]["status"] == status
    assert "token" not in response.text
    assert current(client)["verification"] == "verified"
    assert contexts["one"].push_calls == 1


def test_write_is_under_project_lock(api, monkeypatch):
    client, contexts = api
    original = KnowledgeLifecycle.propose_review
    def propose(core, *args):
        assert contexts["one"].index_lock.locked()
        return original(core, *args)
    monkeypatch.setattr(KnowledgeLifecycle, "propose_review", propose)
    response = client.post("/api/knowledge/proposals?project=one", headers=AGENT,
                           json={"path": "guide.md", "reason": "Check", "evidence": "Source"})
    assert response.status_code == 201


def test_generic_storage_error_no_filesystem_or_secret_leak(api, monkeypatch):
    client, _ = api
    def fail(*args, **kwargs):
        raise RuntimeError("credential-secret /private/path")
    monkeypatch.setattr(KnowledgeLifecycle, "list_documents", fail)
    response = client.get("/api/knowledge?project=one", headers=AGENT)
    assert response.status_code == 500
    assert response.json() == {"detail": "Knowledge operation failed"}


def test_unseen_human_decision_cannot_be_cleared_with_same_content_revision(api):
    client, _ = api
    stale = review_payload(client)
    invalidation = {**stale, "decision": "outdated", "reason": "Source no longer valid"}
    assert client.post("/api/knowledge/reviews?project=one", json=invalidation, headers=ADMIN).status_code == 201
    assert client.post("/api/knowledge/reviews?project=one", json=stale, headers=ADMIN).status_code == 409
    assert current(client)["lifecycle"] == "deprecated"
    fresh = review_payload(client)
    assert fresh["expected_revision"] == stale["expected_revision"]
    assert client.post("/api/knowledge/reviews?project=one", json=fresh, headers=ADMIN).status_code == 201
    assert current(client)["verification"] == "verified"


def test_missing_event_heads_and_malformed_json_do_not_echo_input(api):
    client, _ = api
    body = review_payload(client)
    del body["expected_review_heads"]
    assert client.post("/api/knowledge/reviews?project=one", json=body, headers=ADMIN).status_code == 422
    response = client.post("/api/knowledge/reviews?project=one", content='{"reason":"private-secret"',
                           headers={**ADMIN, "Content-Type": "application/json"})
    assert response.status_code == 422
    assert "private-secret" not in response.text


def test_public_document_endpoint_matches_detail_alias(api):
    client, _ = api
    response = client.get("/api/knowledge/document?project=one&path=guide.md", headers=ADMIN)
    assert response.status_code == 200
    assert response.json()["document"] == current(client)


def test_review_holds_project_lock_and_proposal_does_not_accept_decision(api, monkeypatch):
    client, contexts = api
    original = KnowledgeLifecycle.review
    def review(core, *args, **kwargs):
        assert contexts["one"].index_lock.locked()
        return original(core, *args, **kwargs)
    monkeypatch.setattr(KnowledgeLifecycle, "review", review)
    body = review_payload(client)
    assert client.post("/api/knowledge/reviews?project=one", json=body, headers=ADMIN).status_code == 201
    response = client.post("/api/knowledge/proposals?project=one", headers=AGENT,
                           json={"path": "guide.md", "reason": "Check", "evidence": "Source", "decision": "verify"})
    assert response.status_code == 422


def test_catalog_auth_paging_counts_validation_and_write_invalidation(api):
    client, contexts = api
    assert client.get("/api/knowledge/catalog?project=one").status_code == 401
    assert client.get("/api/knowledge/catalog?project=absent", headers=AGENT).status_code == 404
    docs = Path(contexts["one"].merged_config.docs_path)
    for number in range(30):
        (docs / f"item-{number:02}.md").write_text(f"# Item {number}\nLarge body not in catalog.\n")
    url = "/api/knowledge/catalog?project=one"
    default = client.get(url, headers=AGENT).json()
    assert default["limit"] == 25 and default["total"] == 0
    assert default["counts"]["all"] == 31
    page = client.get(url + "&filter=all", headers=AGENT).json()
    assert len(page["items"]) == 25 and page["next_cursor"]
    query = client.get(url + "&filter=all&q=Item+29", headers=AGENT).json()
    assert query["total"] == 1 and query["counts"] == page["counts"]
    assert "Large body" not in str(page)
    cursor = page["next_cursor"]
    second = client.get(url, params={"project": "one", "filter": "all", "cursor": cursor}, headers=AGENT)
    assert second.status_code == 200 and len(second.json()["items"]) == 6
    assert second.json()["snapshot"] == page["snapshot"]
    assert client.get(url + "&filter=all&cursor=garbage", headers=AGENT).status_code == 400
    assert client.get(url, params={"project": "one", "filter": "unverified", "cursor": cursor}, headers=AGENT).status_code == 400
    for query in ("limit=0", "limit=101", "filter=invalid"):
        assert client.get(url + "&" + query, headers=AGENT).status_code == 422
    proposal = {"path": "guide.md", "reason": "Changed upstream", "evidence": "Source reference"}
    assert client.post("/api/knowledge/proposals?project=one", json=proposal, headers=AGENT).status_code == 201
    assert client.get(url, params={"project": "one", "filter": "all", "cursor": cursor}, headers=AGENT).status_code == 409
    attention = client.get(url, headers=AGENT).json()
    assert attention["total"] == 1 and attention["items"][0]["proposal_count"] == 1
    assert client.get("/api/knowledge/catalog?project=two", headers=AGENT).json()["total"] == 0
    body = review_payload(client)
    assert client.post("/api/knowledge/reviews?project=one", json=body, headers=ADMIN).status_code == 201
    assert client.get(url, headers=AGENT).json()["total"] == 0
    first = client.get(url + "&filter=all", headers=AGENT).json()
    refreshed = client.get(url + "&filter=all&refresh=true", headers=AGENT).json()
    assert refreshed["snapshot"] != first["snapshot"]
    assert client.get(url, params={"project": "one", "filter": "all", "cursor": first["next_cursor"]}, headers=AGENT).status_code == 409


def test_catalog_cannot_supply_a_stale_verification_for_live_detail(api):
    client, contexts = api
    assert client.post("/api/knowledge/reviews?project=one", json=review_payload(client), headers=ADMIN).status_code == 201
    result = client.get("/api/knowledge/catalog?project=one&filter=all", headers=AGENT).json()
    assert result["items"][0]["verification"] == "verified"
    stale = review_payload(client)
    (Path(contexts["one"].merged_config.docs_path) / "guide.md").write_text("# Changed in Git\n")
    assert current(client)["verification"] == "unverified"
    assert client.post("/api/knowledge/reviews?project=one", json=stale, headers=ADMIN).status_code == 409
    tasks = client.get("/api/knowledge/catalog?project=one", headers=AGENT).json()
    assert tasks["items"][0]["changed_after_verification"] is True
    assert tasks["items"][0]["verification"] == "unverified"


def test_auth_dependencies_not_replaced_by_router():
    app = FastAPI()
    def auth():
        return "machine"
    def broken_admin():
        return None
    registry = SimpleNamespace(get=lambda name: pytest.fail("must reject missing human before storage"))
    app.include_router(create_knowledge_router(registry, broken_admin, auth))
    with TestClient(app) as client:
        response = client.post("/api/knowledge/reviews?project=one", json={
            "path": "guide.md", "expected_revision": "a" * 64, "expected_review_heads": [],
            "decision": "verify", "reason": "Check"})
    assert response.status_code == 403
