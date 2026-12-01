"""Facts wired through production factories, with real project-local storage."""
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import threading
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from flaiwheel import project
from flaiwheel.config import Config
from flaiwheel.knowledge_facts import FactStore
from flaiwheel.project import ProjectConfig, ProjectRegistry
from flaiwheel.server import create_mcp_server
from flaiwheel.web import create_web_app


BODY = {"subject": "service-a", "predicate": "endpoint", "object": "host-a:80", "environment": "prod"}
TOOLS = {"create_knowledge_fact", "list_knowledge_facts", "fact_conflicts", "fact_impact"}


class FakeIndexer:
    def __init__(self, *args, **kwargs):
        self.indexed = []

    @property
    def stats(self):
        return {"total_chunks": len(self.indexed), "docs_path": "fixture-docs"}

    def index_single(self, path, content):
        self.indexed.append((path, content))
        return 1


@pytest.fixture
def env(monkeypatch):
    root = Path.cwd() / (".facts-integration-" + uuid.uuid4().hex)
    root.mkdir()
    monkeypatch.setattr(project, "DocsIndexer", FakeIndexer)
    monkeypatch.setattr(project, "GitWatcher", Mock(side_effect=lambda *a, **k: Mock()))
    config = Config(docs_path=str(root / "docs"), vectorstore_path=str(root / "vectors"),
                    connection_mode="remote", mcp_auth_required=False,
                    git_auto_push=False, git_repo_url="")
    registry = ProjectRegistry(config)
    contexts = {}
    for name in ("one", "two"):
        contexts[name] = registry.add(ProjectConfig(name=name, docs_path=str(root / name)),
                                      start_watcher=False)
        Path(contexts[name].merged_config.docs_path).mkdir(parents=True, exist_ok=True)
        contexts[name].watcher.push_pending.return_value = {"status": "disabled", "files": 0}
    auth = Mock()
    auth.verify.side_effect = lambda user, password: (user, password) == ("admin", "password")
    server = create_mcp_server(config, registry)
    app = create_web_app(config, registry, threading.Lock(), auth)
    try:
        with TestClient(app) as client:
            yield SimpleNamespace(client=client, server=server, registry=registry, contexts=contexts)
    finally:
        shutil.rmtree(root)


def call(env, tool, **kwargs):
    return asyncio.run(env.server._tool_manager._tools[tool].run(kwargs))


def test_factory_registers_exact_fact_tools_without_human_review_hook(env):
    names = set(env.server._tool_manager._tools)
    assert TOOLS <= names
    assert {name for name in names if "fact" in name} == TOOLS
    assert not any("review" in name or "confirm" in name or "verify" in name
                   for name in names if "fact" in name)
    for name in TOOLS:
        schema = env.server._tool_manager._tools[name].parameters
        assert "project" in schema["properties"]
        assert "mcp_ctx" not in schema["properties"]


def test_web_and_mcp_share_local_store_and_keep_active_project(env):
    call(env, "set_project", name="one")
    created = env.client.post("/api/facts?project=two", json=BODY, auth=("admin", "password"))
    assert created.status_code == 201, created.text
    first = created.json()
    assert first["verification"] == "unverified"
    listed = json.loads(call(env, "list_knowledge_facts", project="two"))
    fact = listed["facts"][0]
    assert fact["id"] == first["id"]
    assert fact["verification"] == "unverified"
    assert fact["source_path"] is None and fact["source_revision"] is None
    assert fact["valid_from"] is None and fact["valid_to"] is None
    second = json.loads(call(env, "create_knowledge_fact", project="two",
                             **{**BODY, "object": "host-b:80", "depends_on": [first["id"]]}))
    assert second["persisted"] and second["indexed"]
    listed = env.client.get("/api/facts?project=two", auth=("admin", "password")).json()
    assert {item["id"] for item in listed["facts"]} == {first["id"], second["id"]}
    assert json.loads(call(env, "list_knowledge_facts"))["project"] == "one"
    assert not FactStore(env.contexts["one"].merged_config.docs_path).list_facts()
    store = FactStore(env.contexts["two"].merged_config.docs_path)
    assert {fact.id for fact in store.list_facts()} == {first["id"], second["id"]}
    assert {path for path, _ in env.contexts["two"].indexer.indexed} == {
        first["path"], second["path"]}
    for path, content in env.contexts["two"].indexer.indexed:
        assert (Path(env.contexts["two"].merged_config.docs_path) / path).read_text() == content


def test_factory_conflict_and_impact_tools_are_read_only_candidates(env):
    first = json.loads(call(env, "create_knowledge_fact", project="two", **BODY))
    second = json.loads(call(env, "create_knowledge_fact", project="two",
                             **{**BODY, "object": "other", "depends_on": [first["id"]]}))
    docs = Path(env.contexts["two"].merged_config.docs_path)
    before = {p.relative_to(docs): p.read_bytes() for p in docs.rglob("*") if p.is_file()}
    assert json.loads(call(env, "fact_conflicts", project="two"))["conflicts"] == []
    conflicts = json.loads(call(env, "fact_conflicts", project="two",
                                single_valued_predicates=["endpoint"]))
    assert len(conflicts["conflicts"]) == 1
    assert conflicts["conflicts"][0]["certainty"] == "possible"
    impact = json.loads(call(env, "fact_impact", project="two", entity=first["id"]))["impact"]
    assert second["id"] in impact["entity_ids"]
    assert json.loads(call(env, "fact_impact", project="one", entity=first["id"]))["impact"]["entity_ids"] == []
    assert before == {p.relative_to(docs): p.read_bytes() for p in docs.rglob("*") if p.is_file()}


def test_web_auth_explicit_project_and_only_fixed_asset(env):
    for path in ("/", "/facts-panel.js", "/api/facts?project=one",
                 "/api/facts/conflicts?project=one", "/api/facts/impact?project=one&entity=a"):
        assert env.client.get(path).status_code == 401
        assert env.client.get(path, auth=("admin", "password")).status_code == 200
    assert env.client.post("/api/facts?project=one", json=BODY).status_code == 401
    assert env.client.get("/api/facts", auth=("admin", "password")).status_code == 422
    assert env.client.get("/api/facts?project=missing", auth=("admin", "password")).status_code == 404
    assert "error" in json.loads(call(env, "list_knowledge_facts", project="missing"))
    for path in ("/templates/facts-panel.html", "/templates/facts-panel.js", "/facts-panel.html", "/facts-panel.js/other"):
        assert env.client.get(path, auth=("admin", "password")).status_code == 404
    script = env.client.get("/facts-panel.js?path=server.py", auth=("admin", "password"))
    assert "javascript" in script.headers["content-type"]
    assert script.text == (Path(project.__file__).parent / "templates/facts-panel.js").read_text()
    assert env.client.post("/api/facts/confirm?project=one", json=BODY,
                           auth=("admin", "password")).status_code == 404


def test_panel_mounted_with_project_change_loading_not_polling(env):
    page = env.client.get("/", auth=("admin", "password")).text
    assert 'id="facts-panel"' in page and '<!-- FACTS_PANEL -->' not in page
    assert 'href="#facts-panel"' in page
    assert '<script src="/facts-panel.js"></script>' in page
    stats = page.split('async function loadStats()', 1)[1].split('async function', 1)[0]
    assert 'refreshFactsProject' not in stats and 'loadFactsPanel' not in stats
    for start, end in (("async function loadProjects()", "function switchProject()"),
                       ("function switchProject()", "function showAddProjectModal()")):
        assert "refreshFactsProject();" in page.split(start, 1)[1].split(end, 1)[0]
    if not shutil.which("node"):
        pytest.skip("Node.js unavailable")
    refresh = page.split('function refreshFactsProject()', 1)[1].split('function refreshKnowledgeProject()', 1)[0]
    script = """
const assert = require('node:assert/strict');
let currentProject = '', factsPanelProject = null, knowledgePanelProject = null;
let loads = [];
let window = {loadFactsPanel: () => loads.push(currentProject)};
function refreshFactsProject() REFRESH
refreshFactsProject(); refreshFactsProject();
currentProject = 'one'; refreshFactsProject(); refreshFactsProject();
currentProject = 'two'; refreshFactsProject();
currentProject = ''; refreshFactsProject();
assert.deepEqual(loads, ['', 'one', 'two', '']);
""".replace("REFRESH", refresh)
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
