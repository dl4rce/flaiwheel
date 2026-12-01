"""MCP registry contracts with real project-local fact/lifecycle persistence."""
import asyncio
import json
from pathlib import Path
import shutil
import threading
from types import SimpleNamespace
from uuid import uuid4

from mcp.server.fastmcp import FastMCP
import pytest

from flaiwheel.facts_tools import register_fact_tools
from flaiwheel.knowledge_facts import FactStore
from flaiwheel.knowledge_lifecycle import AuthenticatedHuman, KnowledgeLifecycle


BODY = {"subject": "service-a", "predicate": "endpoint", "object": "host-a:80", "environment": "prod"}


@pytest.fixture
def tools():
    root = Path.cwd() / (".facts-tools-test-" + uuid4().hex)
    root.mkdir()
    contexts = {}
    for name in ("one", "two"):
        docs = root / name
        docs.mkdir()
        (docs / "evidence.md").write_text("---\nid: evidence\nstatus: active\n---\n# Evidence\n")
        ctx = SimpleNamespace(name=name, merged_config=SimpleNamespace(docs_path=str(docs)),
                              index_lock=threading.Lock(), index_result=2, indexed=[],
                              push_result={"status": "ok", "files": 1}, pushes=0)

        def index(path, content, ctx=ctx):
            assert ctx.index_lock.locked()
            assert (Path(ctx.merged_config.docs_path) / path).read_text() == content
            ctx.indexed.append((path, content))
            if isinstance(ctx.index_result, Exception):
                raise ctx.index_result
            return ctx.index_result

        def push(ctx=ctx):
            assert not ctx.index_lock.locked()
            assert FactStore(ctx.merged_config.docs_path).list_facts()
            ctx.pushes += 1
            if isinstance(ctx.push_result, Exception):
                raise ctx.push_result
            return ctx.push_result

        ctx.indexer = SimpleNamespace(index_single=index)
        ctx.watcher = SimpleNamespace(push_pending=push)
        contexts[name] = ctx
    calls = []

    def resolve(project, mcp_ctx):
        calls.append((project, mcp_ctx))
        return contexts.get(project or "one"), "Unknown project"

    mcp = FastMCP("facts-contract")
    register_fact_tools(mcp, resolve)
    try:
        yield mcp, contexts, calls
    finally:
        shutil.rmtree(root)


def call(tools, name, **kwargs):
    async def invoke():
        result = await tools[0].call_tool(name, kwargs)
        if isinstance(result, tuple):
            result = result[0]
        if isinstance(result, dict):
            return result
        return json.loads(result[0].text)
    return asyncio.run(invoke())


def create(tools, **kwargs):
    return call(tools, "create_knowledge_fact", **{**BODY, **kwargs})


def listing(tools, **kwargs):
    return call(tools, "list_knowledge_facts", **kwargs)


def test_registry_has_only_candidate_tools_and_bounded_schema(tools):
    registered = {t.name: t for t in asyncio.run(tools[0].list_tools())}
    assert set(registered) == {"create_knowledge_fact", "list_knowledge_facts", "fact_conflicts", "fact_impact"}
    assert "mcp_ctx" not in registered["create_knowledge_fact"].inputSchema["properties"]
    assert "verification" not in registered["create_knowledge_fact"].inputSchema["properties"]
    assert registered["list_knowledge_facts"].inputSchema["properties"]["top_k"]["maximum"] == 1000
    assert "not truth" in registered["list_knowledge_facts"].description


def test_create_persists_unverified_indexes_and_pushes_without_project_mutation(tools):
    result = create(tools, project="one", source_path="evidence.md", source_revision="asserted-rev",
                    observed_at="2026-01-02T00:00:00Z")
    assert result["persisted"] and result["indexed"] and result["chunks"] == 2
    assert result["verification"] == "unverified"
    assert result["push"] == {"status": "ok", "files": 1, "error": None}
    ctx = tools[1]["one"]
    content = (Path(ctx.merged_config.docs_path) / result["path"]).read_text()
    assert 'verification: "unverified"' in content
    assert ctx.indexed == [(result["path"], content)]
    fact = listing(tools)["facts"][0]
    assert fact["source_path"] == "evidence.md" and fact["source_revision"] == "asserted-rev"
    assert fact["observed_at"] == "2026-01-02T00:00:00+00:00"
    assert fact["valid_from"] is None and fact["verification"] == "unverified"
    assert tools[2][0][0] == "one" and tools[2][1][0] is None
    assert listing(tools, project="two")["facts"] == []
    assert tools[1]["two"].pushes == 0
    assert listing(tools, project="absent") == {"error": "Unknown project"}


def test_current_temporal_and_lifecycle_verification(tools):
    result = create(tools, valid_from="2020-01-01T00:00:00Z", valid_to="2021-01-01T00:00:00Z")
    create(tools, environment="staging")
    lifecycle = KnowledgeLifecycle(tools[1]["one"].merged_config.docs_path)
    state = lifecycle.inspect_document(result["path"])
    lifecycle.review(result["path"], state["revision"], "verify", AuthenticatedHuman("admin"),
                     "Checked", expected_review_heads=state["review_heads"])
    assert listing(tools, environment="prod")["facts"][0]["verification"] == "verified"
    state = lifecycle.inspect_document(result["path"])
    lifecycle.review(result["path"], state["revision"], "outdated", AuthenticatedHuman("admin"),
                     "Replaced", expected_review_heads=state["review_heads"])
    assert listing(tools, environment="prod")["facts"] == []
    facts = listing(tools, historical=True, as_of="2020-06-01T00:00:00Z")["facts"]
    assert len(facts) == 1 and facts[0]["lifecycle"] == "deprecated"
    assert listing(tools, historical=True, as_of="2021-01-01T00:00:00Z")["facts"] == []
    assert listing(tools, historical=True, top_k=1)["truncated"]


def test_frontmatter_cannot_self_verify_and_content_edit_expires_review(tools):
    result = create(tools)
    lifecycle = KnowledgeLifecycle(tools[1]["one"].merged_config.docs_path)
    state = lifecycle.inspect_document(result["path"])
    lifecycle.review(result["path"], state["revision"], "verify", AuthenticatedHuman("admin"),
                     "Checked", expected_review_heads=state["review_heads"])
    assert listing(tools)["facts"][0]["verification"] == "verified"
    path = Path(tools[1]["one"].merged_config.docs_path) / result["path"]
    path.write_text(path.read_text().replace('verification: "unverified"', 'verification: "verified"'))
    assert listing(tools)["facts"][0]["verification"] == "unverified"


def test_conflicts_opt_in_and_impact_project_local_read_only(tools):
    first = create(tools)
    second = create(tools, object="host-b:80", depends_on=[first["id"]])
    create(tools, project="two", depends_on=[first["id"]])
    docs = Path(tools[1]["one"].merged_config.docs_path)
    before = {p.relative_to(docs): p.read_bytes() for p in docs.rglob("*") if p.is_file()}
    assert call(tools, "fact_conflicts")["conflicts"] == []
    conflicts = call(tools, "fact_conflicts", single_valued_predicates=["endpoint"], environment="prod")
    assert len(conflicts["conflicts"]) == 1
    assert conflicts["conflicts"][0]["certainty"] == "possible"
    impact = call(tools, "fact_impact", entity=first["id"])["impact"]
    assert impact == {"entity_ids": [second["id"]], "truncated": False}
    assert call(tools, "fact_impact", entity=first["id"], max_depth=0)["impact"]["truncated"]
    assert "error" in call(tools, "fact_impact", entity=first["id"], max_documents=1)
    assert before == {p.relative_to(docs): p.read_bytes() for p in docs.rglob("*") if p.is_file()}
    assert tools[1]["one"].pushes == 2


@pytest.mark.parametrize("changes", [{"source_path": "../two/evidence.md"},
    {"source_path": "/etc/passwd"}, {"source_path": ".git/config.md"},
    {"source_path": "missing.md"}, {"source_path": "linked.md"},
    {"subject": "../secret"}, {"valid_from": "2020-01-01"},
    {"valid_from": "2021-01-01T00:00:00Z", "valid_to": "2020-01-01T00:00:00Z"}])
def test_rejected_provenance_and_invalid_facts_never_write(tools, changes):
    docs = Path(tools[1]["one"].merged_config.docs_path)
    (docs / "linked.md").symlink_to(Path(tools[1]["two"].merged_config.docs_path) / "evidence.md")
    result = create(tools, **changes)
    assert "error" in result and "secret" not in json.dumps(result)
    assert not FactStore(docs).list_facts() and tools[1]["one"].pushes == 0


@pytest.mark.parametrize("name,kwargs", [("list_knowledge_facts", {"top_k": 1001}),
    ("list_knowledge_facts", {"top_k": 0}),
    ("fact_impact", {"entity": "service-a", "max_depth": 33}),
    ("fact_impact", {"entity": "service-a", "max_nodes": 1001}),
    ("fact_impact", {"entity": "service-a", "max_documents": 10001}),
    ("fact_conflicts", {"single_valued_predicates": ["x"] * 51}),
    ("create_knowledge_fact", {**BODY, "object": "x" * 4001}),
    ("create_knowledge_fact", {**BODY, "depends_on": ["x"] * 101})])
def test_mcp_schema_enforces_bounds(tools, name, kwargs):
    with pytest.raises(Exception, match="validation error"):
        call(tools, name, **kwargs)
    assert not tools[2]


def test_invalid_as_of_rejected_on_empty_store(tools):
    assert "error" in listing(tools, as_of="2020-01-01")
    assert "error" in listing(tools, as_of="private-secret")


@pytest.mark.parametrize("index_result", [0, RuntimeError("credential-secret")])
@pytest.mark.parametrize("push_result", [{"status": "disabled"}, {"status": "failed", "error": "credential-secret"}, RuntimeError("credential-secret")])
def test_durable_persistence_and_sanitized_partial_failures(tools, index_result, push_result):
    ctx = tools[1]["one"]
    ctx.index_result, ctx.push_result = index_result, push_result
    result = create(tools)
    assert result["persisted"] and not result["indexed"] and result["chunks"] == 0
    assert result["index_error"] == "Fact persisted; indexing incomplete"
    expected = "disabled" if isinstance(push_result, dict) and push_result["status"] == "disabled" else "failed"
    assert result["push"]["status"] == expected
    assert "credential-secret" not in json.dumps(result)
    assert len(listing(tools)["facts"]) == 1 and ctx.pushes == 1
