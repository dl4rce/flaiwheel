"""Sharing integration through the production Web factory, with a durable policy."""
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from flaiwheel.bugfix_sharing import BugfixSharing
from flaiwheel.config import Config
from flaiwheel.web import create_web_app


@pytest.fixture
def web():
    root = Path.cwd() / (".sharing-web-test-" + uuid.uuid4().hex)
    root.mkdir()
    contexts = {name: SimpleNamespace(name=name, indexer=Mock()) for name in ("one", "two")}
    for ctx in contexts.values():
        ctx.indexer.search.return_value = [{"text": "fix", "source": "bugfix-log/fix.md",
                                           "line_start": 1, "line_end": 2,
                                           "lifecycle": "active", "verification": "verified"}]
    registry = Mock()
    registry.all.side_effect = lambda: list(contexts.values())
    registry.resolve.side_effect = lambda name: contexts.get(name or "one")
    registry.active = "two"
    registry.bugfix_sharing = BugfixSharing(registry, root / "sharing.json")
    config = Config(connection_mode="local", mcp_token_file=str(root / "token"))
    auth = Mock()
    auth.verify.side_effect = lambda user, password: (user, password) == ("admin", "password")
    app = create_web_app(config, registry, threading.Lock(), auth)
    try:
        with TestClient(app) as client:
            yield SimpleNamespace(client=client, registry=registry, contexts=contexts,
                                  config=config, root=root)
    finally:
        shutil.rmtree(root)


def policy(web):
    return {"expected_revision": web.client.get("/api/bugfix-sharing").json()["revision"],
            "enabled": True, "source_opt_ins": ["two"], "destinations": {"one": ["two"]}}


def test_local_policy_changes_require_basic_admin_and_stale_grants_conflict(web):
    body = policy(web)
    for headers in ({}, {"Authorization": "Bearer agent"}):
        assert web.client.put("/api/bugfix-sharing", json=body, headers=headers).status_code == 401
    assert web.client.put("/api/bugfix-sharing", json=body,
                          auth=("admin", "wrong")).status_code == 401
    saved = web.client.put("/api/bugfix-sharing", json=body, auth=("admin", "password"))
    assert saved.status_code == 200
    revoked = {**body, "expected_revision": saved.json()["revision"], "destinations": {}}
    assert web.client.put("/api/bugfix-sharing", json=revoked,
                          auth=("admin", "password")).status_code == 200
    assert web.client.put("/api/bugfix-sharing", json=body,
                          auth=("admin", "password")).status_code == 409
    assert web.client.get("/api/bugfix-sharing").json()["destinations"] == {}


def test_project_learning_uses_existing_factory_basic_admin_and_configured_search(web):
    url = "/api/bugfix-learning?project=one"
    loaded = web.client.get(url).json()
    body = {"expected_revision": loaded["revision"], "read_from": [], "allow_as_source": True}
    for headers in ({}, {"Authorization": "Bearer agent"}):
        assert web.client.put(url, json=body, headers=headers).status_code == 401
    assert web.client.put(url, json=body, auth=("admin", "wrong")).status_code == 401
    allowed = web.client.put(url, json=body, auth=("admin", "password"))
    assert allowed.status_code == 200
    assert allowed.json()["allow_as_source"] is True
    destination = "/api/bugfix-learning?project=two"
    saved = web.client.put(destination, json={
        "expected_revision": allowed.json()["revision"], "read_from": ["one"]},
        auth=("admin", "password"))
    assert saved.status_code == 200
    assert saved.json()["read_from"] == ["one"]
    assert web.registry.bugfix_sharing.snapshot().enabled is True
    result = web.client.post("/api/search?project=two", json={"query": "fix", "type_filter": "bugfix"})
    assert [(hit["source_project"], hit["sharing"]) for hit in result.json()["results"]] == [
        ("two", "local"), ("one", "shared")]
    assert web.registry.active == "two"
    assert web.client.put(url, json=body, auth=("admin", "password")).status_code == 409


def test_assets_are_local_known_authenticated_and_initial_panel_is_mounted(web):
    page = web.client.get("/").text
    assert 'id="bugfix-sharing-panel"' in page
    assert "<!-- SHARING_PANEL -->" not in page
    assert '<script src="/sharing-panel.js"></script>' in page
    assert page.index('</style>') < page.index('href="/brand.css"')
    assert 'href="#connection"' in page
    for path, content_type in (("/sharing-panel.js", "javascript"), ("/brand.css", "text/css")):
        assert content_type in web.client.get(path).headers["content-type"]
        web.config.connection_mode = "remote"
        assert web.client.get(path).status_code == 401
        assert web.client.get(path, auth=("admin", "password")).status_code == 200
        web.config.connection_mode = "local"
    assert web.client.get("/templates/sharing-panel.html").status_code == 404
    stats = page.split('async function loadStats()', 1)[1].split('async function', 1)[0]
    assert 'refreshSharingPanel' not in stats
    refresh = page.split('function refreshSharingPanel()', 1)[1].split('function refreshFactsProject', 1)[0]
    assert 'getLearningPanelProject() === currentProject' in refresh
    assert 'learningPanelCanSwitchProject(currentProject)' in refresh
    assert 'window.loadBugfixSharingPanel();' in refresh
    assert 'sharingPanelProject' not in refresh and 'getElementById' not in refresh
    assert 'refreshSharingPanel();' in page.split('async function loadProjects()', 1)[1].split('function switchProject()', 1)[0]


def test_bugfix_search_uses_shared_scope_and_preserves_metadata_without_context_writes(web):
    assert web.client.put("/api/bugfix-sharing", json=policy(web),
                          auth=("admin", "password")).status_code == 200
    before = (web.root / "sharing.json").read_bytes()
    result = web.client.post("/api/search?project=one", json={"query": "fix", "type_filter": "bugfix"})
    assert result.status_code == 200
    data = result.json()
    assert data["count"] == 2
    assert [(hit["source_project"], hit["sharing"]) for hit in data["results"]] == [
        ("one", "local"), ("two", "shared")]
    assert data["results"][0]["verification"] == "verified"
    assert data["errors"] == data["warnings"] == []
    assert web.registry.active == "two"
    assert (web.root / "sharing.json").read_bytes() == before
    web.registry.set_project.assert_not_called()
    web.contexts["two"].indexer.search.reset_mock()
    data = web.client.post("/api/search?project=one", json={
        "query": "fix", "type_filter": "bugfix", "local_only": True}).json()
    assert data["count"] == 1
    web.contexts["two"].indexer.search.assert_not_called()


def test_partial_shared_errors_and_local_failures_are_safe(web):
    web.client.put("/api/bugfix-sharing", json=policy(web), auth=("admin", "password"))
    web.contexts["two"].indexer.search.side_effect = OSError("SECRET/path")
    body = {"query": "fix", "type_filter": "bugfix"}
    result = web.client.post("/api/search?project=one", json=body)
    assert result.json()["count"] == 1
    assert result.json()["errors"][0]["source_project"] == "two"
    assert "SECRET" not in result.text
    web.contexts["one"].indexer.search.side_effect = OSError("SECRET/path")
    result = web.client.post("/api/search?project=one", json=body)
    assert result.status_code == 503
    assert "SECRET" not in result.text


@pytest.mark.parametrize("value", ["true", 1, None])
def test_local_only_must_be_boolean(web, value):
    assert web.client.post("/api/search?project=one", json={
        "query": "fix", "type_filter": "bugfix", "local_only": value}).status_code == 422


def test_history_requires_explicit_local_scope_and_other_search_is_unchanged(web):
    body = {"query": "fix", "type_filter": "bugfix", "historical": True}
    assert web.client.post("/api/search?project=one", json=body).status_code == 400
    web.contexts["one"].indexer.search.assert_not_called()
    result = web.client.post("/api/search?project=one", json={**body, "local_only": True})
    assert result.json()["results"][0]["source_project"] == "one"
    web.contexts["one"].indexer.search.assert_called_once_with(
        query="fix", top_k=5, type_filter="bugfix", historical=True)
    web.contexts["two"].indexer.search.assert_not_called()
    web.contexts["one"].indexer.search.reset_mock()
    result = web.client.post("/api/search?project=one", json={"query": "guide", "type_filter": "docs"})
    assert set(result.json()) == {"query", "count", "results"}
    web.contexts["one"].indexer.search.assert_called_once_with(query="guide", top_k=5, type_filter="docs")


def test_project_prune_persistence_failure_is_sanitized(web):
    web.registry.remove.side_effect = OSError("SECRET/path")
    result = web.client.delete("/api/projects/one")
    assert result.status_code == 503
    assert "SECRET" not in result.text
    web.registry.save.assert_not_called()


@pytest.mark.parametrize("initial_project", ["", "one"])
def test_project_switch_delegates_to_bound_panel_and_preserves_pending_edits(web, initial_project):
    if not shutil.which("node"):
        pytest.skip("Node.js unavailable")
    page = web.client.get("/").text
    function = page.split('    function refreshSharingPanel()', 1)[1].split(
        '    function refreshFactsProject()', 1)[0]
    script = """
const assert = require('node:assert/strict');
let currentProject = INITIAL_PROJECT, boundProject = null, calls = 0;
let dirty = false, busy = false;
const checks = [];
const window = {
    getLearningPanelProject: () => boundProject,
    learningPanelCanSwitchProject: next => {
        checks.push(next);
        return next === boundProject || (!dirty && !busy);
    },
    loadBugfixSharingPanel: () => { calls++; boundProject = currentProject; },
};
function refreshSharingPanel()""" + function + """
refreshSharingPanel();
assert.equal(calls, 1);
assert.equal(boundProject, INITIAL_PROJECT);
assert.deepEqual(checks, [INITIAL_PROJECT]);
refreshSharingPanel();
assert.equal(calls, 1);
assert.equal(checks.length, 1);
currentProject = 'one';
refreshSharingPanel();
assert.equal(calls, INITIAL_PROJECT ? 1 : 2);
assert.equal(boundProject, 'one');
const beforeSwitch = calls;
dirty = true;
currentProject = 'two';
refreshSharingPanel();
assert.equal(calls, beforeSwitch);
assert.equal(boundProject, 'one');
assert.equal(checks.at(-1), 'two');
currentProject = 'one';
const beforeReturn = checks.length;
refreshSharingPanel();
assert.equal(calls, beforeSwitch);
assert.equal(checks.length, beforeReturn);
currentProject = 'two';
dirty = false;
busy = true;
refreshSharingPanel();
assert.equal(calls, beforeSwitch);
assert.equal(boundProject, 'one');
busy = false;
refreshSharingPanel();
assert.equal(calls, beforeSwitch + 1);
assert.equal(boundProject, 'two');
refreshSharingPanel();
assert.equal(calls, beforeSwitch + 1);
// An explicit panel Reload can change its binding without updating the page.
// The next selector change must consult the live getter, not a stale tracker.
boundProject = 'one';
refreshSharingPanel();
assert.equal(calls, beforeSwitch + 2);
assert.equal(boundProject, 'two');
"""
    script = script.replace("INITIAL_PROJECT", repr(initial_project))
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)
