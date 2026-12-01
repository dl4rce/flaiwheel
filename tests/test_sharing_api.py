"""Standalone API contract using the real atomic policy store, no Web wiring."""
import json
from pathlib import Path
import shutil
from types import SimpleNamespace
from unittest.mock import Mock
import uuid

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
import pytest

from flaiwheel.bugfix_sharing import BugfixSharing
from flaiwheel.sharing_api import create_sharing_router


AUTH = {"Authorization": "Bearer agent"}
ADMIN = {"Authorization": "Basic YWRtaW46cGFzcw=="}
POLICY = {"enabled": True, "source_opt_ins": ["b"], "destinations": {"a": ["b"]}}


@pytest.fixture
def api():
    root = Path.cwd() / (".sharing-api-test-" + uuid.uuid4().hex)
    root.mkdir()
    contexts = {
        name: SimpleNamespace(name=name, indexer=Mock(), token="PRIVATE_TOKEN")
        for name in ("a", "b", "c")
    }
    for ctx in contexts.values():
        ctx.indexer.search.return_value = [{"text": "fix", "source": "bugfix-log/fix.md",
                                           "line_start": 1, "line_end": 2}]
    registry = SimpleNamespace(all=lambda: list(contexts.values()), active="c")
    path = root / "sharing.json"
    sharing = BugfixSharing(registry, path)

    def auth(authorization: str | None = Header(None)):
        if authorization not in (AUTH["Authorization"], ADMIN["Authorization"]):
            raise HTTPException(401, "Authentication required")
        return "bearer" if authorization.startswith("Bearer") else "admin"

    def admin(authorization: str | None = Header(None)):
        if authorization != ADMIN["Authorization"]:
            raise HTTPException(403, "Basic administrator required")
        return "admin"

    app = FastAPI()
    app.include_router(create_sharing_router(registry, sharing, admin, auth))
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield SimpleNamespace(client=client, sharing=sharing, contexts=contexts,
                                  path=path, registry=registry, app=app, admin=admin)
    finally:
        shutil.rmtree(root)


def put(api, body=None, headers=ADMIN):
    payload = {"expected_revision": api.sharing.snapshot().revision,
               **(POLICY if body is None else body)}
    return api.client.put("/api/bugfix-sharing", json=payload, headers=headers)


def search(api, body=None, url="/api/bugfix-search?project=a", headers=AUTH):
    return api.client.post(url, json={"query": "fix"} if body is None else body, headers=headers)


def test_authenticated_disabled_snapshot_is_plain_and_contains_no_credentials(api):
    assert api.client.get("/api/bugfix-sharing").status_code == 401
    response = api.client.get("/api/bugfix-sharing", headers=AUTH)
    assert response.json() == {"revision": api.sharing.snapshot().revision, "enabled": False, "source_opt_ins": [], "destinations": {},
                               "projects": ["a", "b", "c"], "warnings": []}
    assert "PRIVATE_TOKEN" not in response.text
    assert not api.path.exists()
    assert search(api).json()["results"][0]["source_project"] == "a"
    api.contexts["a"].indexer.search.assert_called_once_with("fix", top_k=5, type_filter="bugfix")
    api.contexts["b"].indexer.search.assert_not_called()
    assert api.registry.active == "c"


def test_admin_persists_real_policy_and_search_preserves_provenance(api):
    response = put(api)
    assert response.status_code == 200
    assert json.loads(api.path.read_text()) == {"version": 1, **POLICY}
    assert BugfixSharing(api.registry, api.path).snapshot() == api.sharing.snapshot()
    assert response.json() == api.client.get("/api/bugfix-sharing", headers=AUTH).json()
    result = search(api).json()
    assert [(hit["source_project"], hit["sharing"]) for hit in result["results"]] == [
        ("a", "local"), ("b", "shared")]
    assert result["errors"] == result["warnings"] == []
    assert "source_project" not in api.contexts["a"].indexer.search.return_value[0]
    api.contexts["b"].indexer.search.reset_mock()
    assert search(api, {"query": "fix", "local_only": True}).status_code == 200
    api.contexts["b"].indexer.search.assert_not_called()
    assert api.registry.active == "c"


@pytest.mark.parametrize("headers", [{}, AUTH, {"Authorization": "Basic dXNlcjpiYWQ="}])
def test_only_basic_admin_can_modify_policy(api, headers):
    assert put(api, headers=headers).status_code == 403
    assert not api.path.exists()


def test_adapter_rejects_bearer_even_with_overpermissive_admin_dependency(api):
    api.app.dependency_overrides[api.admin] = lambda: "admin"
    assert put(api, headers=AUTH).status_code == 403
    assert not api.path.exists()


@pytest.mark.parametrize("changes", [
    {"source_opt_ins": ["unknown"]}, {"source_opt_ins": []},
    {"destinations": {"unknown": ["b"]}}, {"destinations": {"a": ["unknown"]}},
    {"destinations": {"b": ["b"]}}, {"source_opt_ins": ["b", "b"]},
    {"destinations": {"a": ["b", "b"]}},
])
def test_invalid_policy_is_400_and_does_not_replace_saved_policy(api, changes):
    assert put(api).status_code == 200
    before = api.path.read_bytes()
    assert put(api, {**POLICY, **changes}).status_code == 400
    assert api.path.read_bytes() == before


@pytest.mark.parametrize("body", [
    {**POLICY, "enabled": "true"}, {**POLICY, "enabled": 1},
    {**POLICY, "source_opt_ins": "b"}, {**POLICY, "destinations": {"a": "b"}},
    {**POLICY, "token": "SECRET_INPUT"}, {"enabled": False, "destinations": {}},
])
def test_strict_policy_schema_no_arbitrary_fields_or_reflected_input(api, body):
    response = put(api, body)
    assert response.status_code == 422
    assert "SECRET_INPUT" not in response.text
    assert not api.path.exists()


def test_atomic_failure_retains_previous_policy_and_sanitizes_errors(api, monkeypatch):
    assert put(api).status_code == 200
    before = api.path.read_bytes()
    snapshot = api.sharing.snapshot()

    def fail(*args):
        raise OSError("PRIVATE_TOKEN /private/config")

    monkeypatch.setattr("flaiwheel.bugfix_sharing.os.replace", fail)
    response = put(api, {**POLICY, "enabled": False})
    assert response.status_code == 500
    assert "PRIVATE_TOKEN" not in response.text
    assert api.path.read_bytes() == before
    assert api.sharing.snapshot() == snapshot
    assert list(api.path.parent.iterdir()) == [api.path]


@pytest.mark.parametrize("body", [
    {"query": "fix", "sources": ["c"]}, {"query": "fix", "source_project": "c"},
    {"query": "fix", "local_only": "false"}, {"query": "fix", "top_k": True},
    {"query": "fix", "top_k": 0}, {"query": "fix", "top_k": 51},
    {"query": "fix", "top_k": 1.5}, {"query": ""}, {"query": " "}, {},
])
def test_search_schema_rejects_broadening_and_invalid_values(api, body):
    assert search(api, body).status_code == 422
    for ctx in api.contexts.values():
        ctx.indexer.search.assert_not_called()


def test_search_requires_auth_and_explicit_known_destination(api):
    assert search(api, headers={}).status_code == 401
    assert search(api, url="/api/bugfix-search").status_code == 422
    assert search(api, url="/api/bugfix-search?project=%20").status_code == 422
    assert search(api, url="/api/bugfix-search?project=unknown").status_code == 400


def test_search_calls_only_federator(api, monkeypatch):
    spy = Mock(wraps=api.sharing.search)
    monkeypatch.setattr(api.sharing, "search", spy)
    assert search(api, {"query": "crash", "top_k": 2, "local_only": True}).status_code == 200
    spy.assert_called_once_with("a", "crash", top_k=2, local_only=True)


def test_remote_failure_is_partial_local_failure_is_not_shared_fallback(api):
    assert put(api).status_code == 200
    api.contexts["b"].indexer.search.side_effect = RuntimeError("PRIVATE_TOKEN")
    response = search(api)
    assert response.status_code == 200
    assert response.json()["errors"] == [{"source_project": "b", "message": "Bugfix search failed."}]
    assert "PRIVATE_TOKEN" not in response.text
    api.contexts["b"].indexer.search.reset_mock()
    api.contexts["a"].indexer.search.side_effect = RuntimeError("PRIVATE_TOKEN")
    response = search(api)
    assert response.status_code == 503
    assert "PRIVATE_TOKEN" not in response.text
    api.contexts["b"].indexer.search.assert_not_called()


def test_invalid_persisted_policy_warns_and_does_not_block_local_search(api):
    api.path.write_text('{"token":"PRIVATE_TOKEN"}')
    api.sharing.reload_policy()
    response = api.client.get("/api/bugfix-sharing", headers=AUTH)
    assert response.json()["enabled"] is False
    assert response.json()["warnings"]
    assert "PRIVATE_TOKEN" not in response.text
    assert search(api).json()["warnings"] == response.json()["warnings"]
    assert put(api).json()["warnings"] == []


def test_disabled_saved_grants_stay_local_and_no_context_search_route(api):
    assert put(api, {**POLICY, "enabled": False}).status_code == 200
    assert search(api).status_code == 200
    api.contexts["b"].indexer.search.assert_not_called()
    assert api.client.post("/api/search", headers=AUTH, json={"query": "fix"}).status_code == 404
    assert api.registry.active == "c"


def test_stale_admin_draft_cannot_restore_revoked_grants(api):
    assert put(api).status_code == 200
    stale = api.client.get("/api/bugfix-sharing", headers=ADMIN).json()
    revoked = put(api, {"enabled": True, "source_opt_ins": [], "destinations": {}})
    assert revoked.status_code == 200
    before = api.path.read_bytes()
    response = put(api, {**POLICY, "enabled": False, "expected_revision": stale["revision"]})
    assert response.status_code == 409
    assert response.json() == {"detail": "Sharing policy changed; reload before saving"}
    assert api.path.read_bytes() == before
    assert api.sharing.snapshot().source_opt_ins == ()
    assert put(api, {"enabled": False, "source_opt_ins": [], "destinations": {},
                     "expected_revision": revoked.json()["revision"]}).status_code == 200


@pytest.mark.parametrize("revision", [None, "", "bad", 1, "g" * 64])
def test_api_requires_well_formed_revision(api, revision):
    payload = dict(POLICY)
    if revision is not None:
        payload["expected_revision"] = revision
    response = api.client.put("/api/bugfix-sharing", json=payload, headers=ADMIN)
    assert response.status_code == 422
    assert not api.path.exists()
