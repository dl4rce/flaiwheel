"""Standalone HTTP contracts with real project-local facts and lifecycle files."""
from datetime import datetime, timezone
from pathlib import Path
import shutil
import threading
from types import SimpleNamespace
import uuid

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
import pytest

from flaiwheel.facts_api import create_facts_router
from flaiwheel.knowledge_facts import FactStore
from flaiwheel.knowledge_lifecycle import AuthenticatedHuman, KnowledgeLifecycle


AUTH = {"Authorization": "Bearer agent"}
BODY = {"subject": "service-a", "predicate": "endpoint", "object": "host-a:80", "environment": "prod"}


@pytest.fixture
def api():
    root = Path.cwd() / (".facts-api-test-" + uuid.uuid4().hex)
    root.mkdir()
    contexts = {}
    for name in ("one", "two"):
        docs = root / name
        docs.mkdir()
        (docs / "evidence.md").write_text("---\nid: evidence\nstatus: active\n---\n# Evidence\n")
        ctx = SimpleNamespace(merged_config=SimpleNamespace(docs_path=str(docs)),
                              index_lock=threading.Lock(), indexed=[], push_calls=0,
                              push_result={"status": "ok", "files": 1}, index_result=2)

        def index(path, content, ctx=ctx):
            assert ctx.index_lock.locked()
            assert (Path(ctx.merged_config.docs_path) / path).read_text() == content
            ctx.indexed.append((path, content))
            if isinstance(ctx.index_result, Exception):
                raise ctx.index_result
            return ctx.index_result

        def push(ctx=ctx):
            assert not ctx.index_lock.locked()
            assert len(FactStore(ctx.merged_config.docs_path).list_facts()) >= 1
            ctx.push_calls += 1
            if isinstance(ctx.push_result, Exception):
                raise ctx.push_result
            return ctx.push_result

        ctx.indexer = SimpleNamespace(index_single=index)
        ctx.watcher = SimpleNamespace(push_pending=push)
        contexts[name] = ctx

    def auth(authorization: str | None = Header(None)):
        if authorization != "Bearer agent":
            raise HTTPException(401, "Authentication required")
        return "agent"

    app = FastAPI()
    app.include_router(create_facts_router(SimpleNamespace(get=contexts.get), auth))
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client, contexts
    finally:
        shutil.rmtree(root)


def post(client, **changes):
    return client.post("/api/facts?project=one", json={**BODY, **changes}, headers=AUTH)


def get(client, endpoint="", **params):
    return client.get("/api/facts" + endpoint, params={"project": "one", **params}, headers=AUTH)


def test_create_indexes_durable_unverified_fact_and_isolates_project(api):
    client, contexts = api
    response = post(client, observed_at="2026-01-02T00:00:00Z", valid_from="2026-01-01T00:00:00Z",
                    source_path="evidence.md", source_revision="asserted-revision")
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["persisted"] and result["indexed"] and result["chunks"] == 2
    assert result["path"] == f'infrastructure-facts/{result["id"]}.md'
    assert result["verification"] == "unverified"
    assert result["push"] == {"status": "ok", "files": 1, "error": None}
    facts = get(client).json()["facts"]
    assert facts[0]["id"] == result["id"]
    assert facts[0]["observed_at"] == "2026-01-02T00:00:00+00:00"
    assert facts[0]["source_revision"] == "asserted-revision"
    assert facts[0]["verification"] == "unverified"
    assert not FactStore(contexts["two"].merged_config.docs_path).list_facts()
    assert contexts["two"].push_calls == 0


@pytest.mark.parametrize("endpoint", ["", "/conflicts", "/impact?entity=service-a"])
def test_auth_and_explicit_existing_project(api, endpoint):
    client, _ = api
    join = "&" if "?" in endpoint else "?"
    url = "/api/facts" + endpoint
    assert client.get(url + join + "project=one").status_code == 401
    assert client.get(url, headers=AUTH).status_code == 422
    response = client.get(url + join + "project=absent", headers=AUTH)
    assert response.status_code == 404
    assert response.json() == {"detail": "Facts project not found"}
    assert client.get(url + join + "project=%20", headers=AUTH).status_code == 422


def test_post_requires_auth_and_project_and_has_no_confirmation_route(api):
    client, _ = api
    assert client.post("/api/facts?project=one", json=BODY).status_code == 401
    assert client.post("/api/facts", json=BODY, headers=AUTH).status_code == 422
    assert client.post("/api/facts/confirm?project=one", json=BODY, headers=AUTH).status_code == 404


def test_current_lifecycle_and_valid_time_are_independent(api):
    client, contexts = api
    old = post(client, valid_from="2020-01-01T00:00:00Z", valid_to="2021-01-01T00:00:00Z").json()
    post(client, object="host-b:80", environment="staging")
    lifecycle = KnowledgeLifecycle(contexts["one"].merged_config.docs_path)
    state = lifecycle.inspect_document(old["path"])
    lifecycle.review(old["path"], state["revision"], "outdated", AuthenticatedHuman("admin"),
                     "Replaced", expected_review_heads=state["review_heads"])
    assert len(get(client).json()["facts"]) == 1
    assert len(get(client, historical=True).json()["facts"]) == 2
    assert get(client, as_of="2020-06-01T00:00:00Z").json()["facts"] == []
    facts = get(client, historical=True, as_of="2020-06-01T00:00:00Z", environment="prod").json()["facts"]
    assert len(facts) == 1 and facts[0]["lifecycle"] == "deprecated"
    assert get(client, historical=True, as_of="2021-01-01T00:00:00Z").json()["facts"] == []
    assert get(client, environment="other").json()["facts"] == []


def test_conflicts_explicit_cardinality_read_only_and_bounded_impact(api):
    client, contexts = api
    first = post(client).json()
    post(client, object="host-b:80", depends_on=[first["id"]])
    post(client, object="host-c:80", environment="staging")
    docs = Path(contexts["one"].merged_config.docs_path)
    before = {p.relative_to(docs): p.read_bytes() for p in docs.rglob("*.md")}
    assert get(client, "/conflicts").json()["conflicts"] == []
    response = get(client, "/conflicts", predicate=["endpoint"], environment="prod")
    assert response.status_code == 200
    assert len(response.json()["conflicts"]) == 1
    assert response.json()["conflicts"][0]["certainty"] == "possible"
    result = get(client, "/impact", entity=first["id"]).json()["impact"]
    assert len(result["entity_ids"]) == 1 and not result["truncated"]
    assert get(client, "/impact", entity=first["id"], max_depth=0).json()["impact"]["truncated"]
    assert get(client, "/impact", entity="service-a", max_documents=1).status_code == 422
    assert before == {p.relative_to(docs): p.read_bytes() for p in docs.rglob("*.md")}
    assert contexts["one"].push_calls == 3
    assert get(client, limit=1).json()["truncated"]


@pytest.mark.parametrize("changes", [{"verification": "verified"}, {"actor": "admin-secret"},
    {"subject": "../secret"}, {"object": "secret\nnewline"}, {"object": "x" * 4001},
    {"depends_on": ["x"] * 101}, {"valid_from": "2026-01-01T00:00:00"},
    {"valid_from": "2026-01-02T00:00:00Z", "valid_to": "2026-01-01T00:00:00Z"},
    {"source_path": "../two/evidence.md"}, {"source_path": "/etc/passwd"},
    {"source_path": ".git/config.md"}, {"source_path": "linked.md"}])
def test_rejected_input_does_not_leak_or_persist(api, changes):
    client, contexts = api
    docs = Path(contexts["one"].merged_config.docs_path)
    (docs / "linked.md").symlink_to(Path(contexts["two"].merged_config.docs_path) / "evidence.md")
    response = post(client, **changes)
    assert response.status_code == 422, response.text
    assert "secret" not in response.text and str(docs) not in response.text
    assert not FactStore(docs).list_facts()
    assert contexts["one"].push_calls == 0


@pytest.mark.parametrize("query", [{"as_of": "private-secret"}, {"as_of": "2020-01-01"},
                                  {"limit": 1001}, {"historical": "private-secret"}])
def test_query_validation_even_on_empty_store(api, query):
    response = get(api[0], **query)
    assert response.status_code == 422 and "private-secret" not in response.text


def test_missing_evidence_and_malformed_json(api):
    client, _ = api
    assert post(client, source_path="missing.md").status_code == 404
    response = client.post("/api/facts?project=one", content='{"object":"private-secret"',
                           headers={**AUTH, "Content-Type": "application/json"})
    assert response.status_code == 422 and "private-secret" not in response.text


@pytest.mark.parametrize("outcome,status", [({"status": "failed", "error": "token-secret"}, "failed"),
    (RuntimeError("token-secret"), "failed"), (None, "failed"),
    ({"status": "disabled"}, "disabled"), ({"status": "noop", "files": -1}, "noop")])
def test_push_reports_actual_sanitized_outcome_after_persistence(api, outcome, status):
    client, contexts = api
    contexts["one"].push_result = outcome
    response = post(client)
    assert response.status_code == 201
    assert response.json()["push"]["status"] == status
    assert "token-secret" not in response.text
    assert len(get(client).json()["facts"]) == 1


@pytest.mark.parametrize("outcome", [0, RuntimeError("credential-secret /private/path")])
def test_index_failure_is_honest_durable_and_still_pushes(api, outcome):
    client, contexts = api
    contexts["one"].index_result = outcome
    response = post(client)
    assert response.status_code == 201
    assert response.json()["indexed"] is False
    assert response.json()["chunks"] == 0
    assert response.json()["push"]["status"] == "ok"
    assert "credential-secret" not in response.text
    assert len(get(client).json()["facts"]) == 1


def test_verification_comes_from_human_lifecycle_not_fact_frontmatter(api):
    client, contexts = api
    result = post(client).json()
    lifecycle = KnowledgeLifecycle(contexts["one"].merged_config.docs_path)
    state = lifecycle.inspect_document(result["path"])
    lifecycle.review(result["path"], state["revision"], "verify", AuthenticatedHuman("admin"),
                     "Checked source", expected_review_heads=state["review_heads"])
    assert get(client).json()["facts"][0]["verification"] == "verified"
    path = Path(contexts["one"].merged_config.docs_path) / result["path"]
    path.write_text(path.read_text().replace('verification: "unverified"', 'verification: "verified"'))
    assert get(client).json()["facts"][0]["verification"] == "unverified"


@pytest.mark.parametrize("endpoint,params", [("/impact", {"entity": "service-a", "max_depth": 33}),
    ("/impact", {"entity": "service-a", "max_nodes": 1001}),
    ("/impact", {"entity": "service-a", "max_documents": 10001}),
    ("/conflicts", {"predicate": ["x"] * 51})])
def test_read_query_work_bounds(api, endpoint, params):
    assert get(api[0], endpoint, **params).status_code == 422


def test_system_view_reads_one_coherent_review_snapshot(api, monkeypatch):
    client, _ = api
    for number in range(3):
        post(client, object=f"host-{number}:80")
    original = KnowledgeLifecycle._read_events
    reads = []

    def read_once(self):
        reads.append(self.root)
        return original(self)

    monkeypatch.setattr(KnowledgeLifecycle, "_read_events", read_once)
    response = get(client, view="system")
    assert response.status_code == 200 and len(response.json()["facts"]) == 3
    assert len(reads) == 1


def test_system_view_is_server_bounded_without_changing_legacy_contract(api):
    client, contexts = api
    store = FactStore(contexts["one"].merged_config.docs_path)
    for number in range(27):
        store.create_fact(**{**BODY, "object": f"host-{number}:80"})
    legacy = get(client).json()
    assert len(legacy["facts"]) == 27 and not legacy["truncated"]
    assert "last_confirmed_at" not in legacy["facts"][0]
    for params in ({"view": "system"}, {"view": "system", "limit": 1000}):
        bounded = get(client, **params).json()
        assert len(bounded["facts"]) == 25 and bounded["truncated"]
        assert all(record["last_confirmed_at"] is None for record in bounded["facts"])
    assert len(get(client, view="system", limit=2).json()["facts"]) == 2
    assert get(client, view="unknown-private-secret").status_code == 422


def test_system_view_exact_identity_environment_competing_values_and_project(api):
    client, _ = api
    first = post(client).json()
    second = post(client, object="host-b:80").json()
    post(client, environment="Prod")
    post(client, environment="prod ")
    post(client, subject="service-A")
    client.post("/api/facts?project=two", json=BODY, headers=AUTH)
    response = get(client, view="system", subject="service-a", environment="prod").json()
    assert {record["id"] for record in response["facts"]} == {first["id"], second["id"]}
    assert {record["object"] for record in response["facts"]} == {"host-a:80", "host-b:80"}
    assert all(record["verification"] == "unverified" for record in response["facts"])
    assert not response["truncated"]
    assert get(client, subject="SERVICE-A", view="system").json()["facts"] == []
    assert get(client, environment=" prod", view="system").json()["facts"] == []


def test_system_confirmation_date_is_review_event_for_matching_revision_only(api):
    client, contexts = api
    created = post(client, observed_at="2020-01-01T00:00:00Z").json()
    now = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    lifecycle = KnowledgeLifecycle(contexts["one"].merged_config.docs_path, clock=lambda: now)
    assert get(client, view="system").json()["facts"][0]["last_confirmed_at"] is None
    state = lifecycle.inspect_document(created["path"])
    lifecycle.review(created["path"], state["revision"], "verify", AuthenticatedHuman("admin"),
                     "Checked locally", expected_review_heads=state["review_heads"])
    record = get(client, view="system").json()["facts"][0]
    assert record["last_confirmed_at"] == now.isoformat()
    assert record["verification"] == "verified"
    state = lifecycle.inspect_document(created["path"])
    lifecycle.review(created["path"], state["revision"], "needs_review", AuthenticatedHuman("admin"),
                     "New question", expected_review_heads=state["review_heads"])
    record = get(client, view="system").json()["facts"][0]
    assert record["verification"] == "needs_review"
    assert record["last_confirmed_at"] == now.isoformat()
    path = Path(contexts["one"].merged_config.docs_path) / created["path"]
    path.write_text(path.read_text() + "\nChanged evidence.\n")
    record = get(client, view="system").json()["facts"][0]
    assert record["verification"] == lifecycle.inspect_document(created["path"])["verification"]
    assert record["verification"] != "verified" and record["last_confirmed_at"] is None


def test_system_view_preserves_current_and_historical_lifecycle(api):
    client, contexts = api
    created = post(client).json()
    lifecycle = KnowledgeLifecycle(contexts["one"].merged_config.docs_path)
    state = lifecycle.inspect_document(created["path"])
    lifecycle.review(created["path"], state["revision"], "outdated", AuthenticatedHuman("admin"),
                     "Retired", expected_review_heads=state["review_heads"])
    assert get(client, view="system").json()["facts"] == []
    old = get(client, view="system", historical=True).json()["facts"][0]
    assert old["lifecycle"] == "deprecated" and old["last_confirmed_at"] is None


def test_corrupt_storage_returns_safe_error(api):
    client, contexts = api
    post(client)
    path = next((Path(contexts["one"].merged_config.docs_path) / "infrastructure-facts").glob("*.md"))
    path.write_text("---\nsecret malformed\n---\n")
    response = get(client)
    assert response.status_code == 422 and "secret" not in response.text
