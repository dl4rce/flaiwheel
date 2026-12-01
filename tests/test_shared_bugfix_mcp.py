"""MCP sharing contracts using the real registry/policy without embedding models."""
import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from flaiwheel import project
from flaiwheel.config import Config
from flaiwheel.project import ProjectConfig, ProjectRegistry
from flaiwheel.server import create_mcp_server


class FakeIndexer:
    def __init__(self, *args, **kwargs):
        self.results = []
        self.calls = []
        self.error = False

    def search(self, query, top_k=5, **kwargs):
        self.calls.append((query, top_k, kwargs))
        if self.error:
            raise RuntimeError("SECRET backend credentials")
        return self.results[:top_k]

    @property
    def stats(self):
        return {"total_chunks": len(self.results), "docs_path": "fixture-docs"}

    def index_single(self, filename, content):
        return 1


def hit(text, **overrides):
    return dict(dict(source="bugfix-log/same.md", line_start=1, line_end=4,
                     heading="Fix", relevance=90, type="bugfix", text=text,
                     source_state="present", current=True, lifecycle="active",
                     verification="verified", document_revision="same", current_revision="same"),
                **overrides)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(project, "DocsIndexer", FakeIndexer)
    monkeypatch.setattr(project, "GitWatcher", Mock(side_effect=lambda *a, **k: Mock()))
    cfg = Config(docs_path=str(tmp_path / "docs"), vectorstore_path=str(tmp_path / "vectors"),
                 git_auto_push=False, git_repo_url="")
    registry = ProjectRegistry(cfg)
    contexts = {}
    for name in ("a", "b", "c"):
        contexts[name] = registry.add(ProjectConfig(name=name, docs_path=str(tmp_path / name)),
                                      start_watcher=False)
        contexts[name].indexer.results = [hit("marker-" + name)]
    server = create_mcp_server(cfg, registry)
    return server, registry, contexts


def call(env, tool="search_bugfixes", **kwargs):
    return asyncio.run(env[0]._tool_manager._tools[tool].run(kwargs))


def enable(env):
    env[1].bugfix_sharing.save_policy(enabled=True, source_opt_ins=["b", "c"],
                                    destinations={"a": ["b"], "b": ["c"]})


def test_default_disabled_and_configured_directional_search(env):
    call(env, "set_project", name="a")
    assert "marker-a" in call(env, query="fix")
    assert not env[2]["b"].indexer.calls
    enable(env)
    output = call(env, query="fix")
    assert "marker-a" in output and "marker-b" in output and "marker-c" not in output
    assert '"source_project": "a", "sharing": "local"' in output
    assert '"source_project": "b", "sharing": "shared"' in output
    assert '"verification": "verified"' in output
    assert '"lifecycle": "active"' in output
    assert not env[2]["c"].indexer.calls
    assert env[2]["b"].indexer.calls == [("fix", 5, {"type_filter": "bugfix"})]
    assert env[2]["a"].indexer.results[0].get("source_project") is None


def test_local_scope_and_other_searches_do_not_expand(env):
    enable(env)
    for tool, kwargs in (("search_bugfixes", {"scope": "local"}), ("search_docs", {}),
                         ("search_by_type", {"doc_type": "bugfix"})):
        output = call(env, tool, query="fix", project="a", **kwargs)
        assert "marker-a" in output and "marker-b" not in output
    assert not env[2]["b"].indexer.calls
    assert not env[2]["c"].indexer.calls


def test_explicit_destination_preserves_active_write_context_and_telemetry(env):
    enable(env)
    call(env, "set_project", name="a")
    before_a = env[0].get_telemetry_data().get("a", {}).get("searches", 0)
    output = call(env, query="fix", project="b")
    assert "marker-b" in output and "marker-c" in output and "marker-a" not in output
    data = env[0].get_telemetry_data()
    assert data["b"]["bugfix_searches"] == 1
    assert data.get("a", {}).get("searches", 0) == before_a
    assert data.get("c", {}).get("searches", 0) == 0
    assert "a" in call(env, "get_active_project")
    output = call(env, "write_bugfix_summary", title="Destination isolation",
                  root_cause="A shared search must not change the active write destination.",
                  solution="Explicit search destination remains read-only and session binding stays unchanged.",
                  lesson_learned="Keep active write project independent from shared source results.")
    assert "Saved" in output
    assert list(Path(env[2]["a"].merged_config.docs_path).glob("bugfix-log/*.md"))
    assert not list(Path(env[2]["b"].merged_config.docs_path).glob("bugfix-log/*.md"))
    assert not list(Path(env[2]["c"].merged_config.docs_path).glob("bugfix-log/*.md"))


def test_history_requires_explicit_local_scope_and_preserves_lifecycle(env):
    enable(env)
    for kwargs in ({}, {"scope": "configured"}):
        assert "requires explicit scope='local'" in call(env, query="fix", project="a", historical=True, **kwargs)
    assert not any(ctx.indexer.calls for ctx in env[2].values())
    env[2]["a"].indexer.results = [hit("old", lifecycle="deprecated", current=False)]
    output = call(env, query="fix", project="a", historical=True, scope="local")
    assert "HISTORICAL mode" in output
    assert '"lifecycle": "deprecated"' in output
    assert '"verification": "unverified"' in output
    assert '"sharing": "local"' in output
    assert env[2]["a"].indexer.calls == [("fix", 5, {"type_filter": "bugfix", "historical": True})]
    assert not env[2]["b"].indexer.calls


def test_partial_failure_empty_results_and_invalid_policy_are_explicit(env):
    enable(env)
    env[2]["b"].indexer.error = True
    output = call(env, query="fix", project="a")
    assert "Partial bugfix results" in output and "marker-a" in output
    assert "SECRET" not in output
    env[2]["a"].indexer.results = []
    output = call(env, query="fix", project="a")
    assert "Partial bugfix results" in output and "No similar bugfixes" in output
    service = env[1].bugfix_sharing
    service._path.write_text("invalid JSON SECRET")
    service.reload_policy()
    output = call(env, query="fix", project="a")
    assert "sharing is disabled" in output and "No similar bugfixes" in output
    assert "SECRET" not in output


def test_local_and_unexpected_service_failure_never_fallback(env, monkeypatch):
    enable(env)
    env[2]["a"].indexer.error = True
    output = call(env, query="fix", project="a")
    assert "Local bugfix search failed" in output and "no shared fallback" in output
    assert "SECRET" not in output and not env[2]["b"].indexer.calls
    env[2]["a"].indexer.error = False
    monkeypatch.setattr(env[1].bugfix_sharing, "search", Mock(side_effect=RuntimeError("SECRET")))
    output = call(env, query="fix", project="a")
    assert "Bugfix search failed" in output and "SECRET" not in output
    assert len(env[2]["a"].indexer.calls) == 1
    assert not env[2]["b"].indexer.calls


@pytest.mark.parametrize("top_k", [0, -1, 51])
def test_top_k_bounds_rejected_without_search(env, top_k):
    assert "integer from 1 to 50" in call(env, query="fix", project="a", top_k=top_k)
    assert not any(ctx.indexer.calls for ctx in env[2].values())


@pytest.mark.parametrize("top_k", [1.5, "not-an-integer"])
def test_noninteger_top_k_rejected_by_mcp(env, top_k):
    with pytest.raises(ToolError, match="top_k"):
        call(env, query="fix", project="a", top_k=top_k)
    assert not any(ctx.indexer.calls for ctx in env[2].values())


def test_historical_backend_failure_is_sanitized_without_shared_fallback(env):
    enable(env)
    env[2]["a"].indexer.error = True
    output = call(env, query="fix", project="a", historical=True, scope="local")
    assert "Bugfix search failed" in output and "SECRET" not in output
    assert not env[2]["b"].indexer.calls


@pytest.mark.parametrize("top_k", [1, 50])
def test_top_k_valid_global_cap(env, top_k):
    enable(env)
    output = call(env, query="fix", project="a", top_k=top_k)
    assert output.count("Source project:") == min(top_k, 2)


def test_scope_schema_rejects_unknown_scope_and_resolves_destination_once(env, monkeypatch):
    tool = env[0]._tool_manager._tools["search_bugfixes"]
    assert tool.parameters["properties"]["scope"]["enum"] == ["configured", "local"]
    assert tool.parameters["properties"]["scope"]["default"] == "configured"
    with pytest.raises(ToolError, match="literal_error"):
        call(env, query="fix", project="a", scope="all")
    resolve = Mock(wraps=env[1].resolve)
    monkeypatch.setattr(env[1], "resolve", resolve)
    call(env, query="fix", project="a")
    resolve.assert_called_once_with("a")
    assert "not found" in call(env, query="fix", project="missing")
