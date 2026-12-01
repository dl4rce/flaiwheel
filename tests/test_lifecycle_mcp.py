"""MCP lifecycle boundary tests without embedding models or a vector database."""
import asyncio
import json
import threading
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from flaiwheel.bugfix_sharing import BugfixSharing
from flaiwheel.config import Config
from flaiwheel.knowledge_lifecycle import AuthenticatedHuman, KnowledgeLifecycle
from flaiwheel.server import create_mcp_server


@pytest.fixture
def env(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "guide.md").write_text("# Guide\n\nOriginal observation.\n")
    cfg = Config(docs_path=str(docs), vectorstore_path=str(tmp_path / "vectors"),
                 git_auto_push=False, git_repo_url="")
    ctx = SimpleNamespace(name="dummy", merged_config=cfg, index_lock=threading.Lock(),
                          indexer=MagicMock(), watcher=MagicMock(), health=MagicMock())
    ctx.watcher.push_pending.return_value = {"status": "disabled"}
    registry = MagicMock()
    registry.all.return_value = [ctx]
    registry.get.side_effect = lambda name: ctx if name == "dummy" else None
    registry.resolve.side_effect = lambda name: ctx if name in (None, "dummy") else None
    registry.names.return_value = ["dummy"]
    registry.bugfix_sharing = BugfixSharing(registry, tmp_path / "sharing.json")
    return create_mcp_server(cfg, registry), ctx, KnowledgeLifecycle(docs)


def call(env, name, **kwargs):
    return asyncio.run(env[0]._tool_manager._tools[name].run(kwargs))


SEARCHES = [
    ("search_docs", {}, None),
    ("search_bugfixes", {}, "bugfix"),
    ("search_by_type", {"doc_type": "architecture"}, "architecture"),
    ("search_tests", {}, "test"),
]


def hit(**overrides):
    return dict(source="guide.md", line_start=1, line_end=3, heading="Guide",
                relevance=90, type="docs", text="Original observation.",
                **overrides)


@pytest.mark.parametrize("name,arguments,type_filter", SEARCHES)
@pytest.mark.parametrize("historical", [False, True])
def test_search_history_opt_in_and_review_labels(env, name, arguments, type_filter, historical):
    # The default must still work with old search mocks lacking historical kwargs.
    def search(query, top_k, type_filter=None, **options):
        assert options == ({"historical": True} if historical else {})
        return [hit(lifecycle="superseded", verification="needs_review", current=False,
                    source_state="present", review_due=True, replacement="new.md",
                    warnings=["Review required"], reasons=["Changed"], proposals=[{"reason": "Check"}])]

    env[1].indexer.search.side_effect = search
    scope = {"scope": "local"} if name == "search_bugfixes" and historical else {}
    output = call(env, name, query="guide", historical=historical, **arguments, **scope)
    expected = {"top_k": 5, **({"type_filter": type_filter} if type_filter else {}),
                **({"historical": True} if historical else {})}
    env[1].indexer.search.assert_called_once_with("guide", **expected)
    assert "unverified or review-due" in output
    assert ('HISTORICAL mode' in output) is historical
    for label in ('"lifecycle": "superseded"', '"review_due": true', '"replacement": "new.md"',
                  '"source": "guide.md"', 'Review required', 'Changed', 'Check'):
        assert label in output


@pytest.mark.parametrize("source_state,current,indexed,live", [
    ("stale", False, "old", "new"), ("present", True, "old", "new"),
    ("missing", False, "old", "old"), ("virtual", False, None, None),
])
def test_stale_chunks_never_inherit_verification(env, source_state, current, indexed, live):
    env[1].indexer.search.return_value = [hit(
        lifecycle="active", verification="verified", source_state=source_state,
        current=current, document_revision=indexed, current_revision=live)]
    for name in ("search_docs", "get_file_context"):
        output = call(env, name, **({"query": "guide", "historical": True}
                                  if name == "search_docs" else {"filename": "guide.py"}))
        assert '"verification": "unverified"' in output
        assert '"verification": "verified"' not in output
        assert "unverified or review-due" in output


def test_verified_current_source_and_datetime_metadata(env):
    env[1].indexer.search.return_value = [hit(
        lifecycle="active", verification="verified", source_state="present", current=True,
        document_revision="same", current_revision="same",
        review_due_at=datetime(2026, 12, 1, tzinfo=timezone.utc))]
    output = call(env, "get_file_context", filename="guide.py")
    assert '"verification": "verified"' in output
    assert "2026-12-01 00:00:00+00:00" in output


def test_inspect_propose_history_persist_without_confirmation(env):
    original = (env[2].root / "guide.md").read_bytes()
    detail = json.loads(call(env, "inspect_knowledge", path="guide.md"))
    assert detail["document"]["content"].startswith("# Guide")
    assert detail["document"]["verification"] == "unverified"

    def push():
        assert not env[1].index_lock.locked()
        assert len(env[2].history("guide.md")["events"]) == 1
        return {"status": "blocked", "error": "SECRET", "findings": ["SECRET"]}

    env[1].watcher.push_pending.side_effect = push
    proposed_text = call(env, "propose_knowledge_review", path="guide.md", reason="Check claim",
                         evidence="Observed different behavior")
    proposed = json.loads(proposed_text)
    assert proposed["persisted"] is True
    assert proposed["push"]["status"] == "blocked"
    assert "SECRET" not in proposed_text
    history = json.loads(call(env, "knowledge_history", path="guide.md"))
    assert history["events"] == [proposed["event"]]
    state = env[2].inspect_document("guide.md")
    assert state["verification"] == "needs_review"
    assert state["lifecycle"] == "active"
    assert (env[2].root / "guide.md").read_bytes() == original
    assert not env[1].indexer.mock_calls


def test_edit_expires_human_verification(env):
    core = env[2]
    document = core.inspect_document("guide.md")
    core.review("guide.md", document["revision"], "verify", AuthenticatedHuman("reviewer"),
                "Read full content", expected_review_heads=document["review_heads"])
    assert json.loads(call(env, "inspect_knowledge", path="guide.md"))["document"]["verification"] == "verified"
    (core.root / "guide.md").write_text("# Guide\n\nEdited observation.\n")
    assert json.loads(call(env, "inspect_knowledge", path="guide.md"))["document"]["verification"] != "verified"


@pytest.mark.parametrize("tool", ["inspect_knowledge", "knowledge_history", "propose_knowledge_review"])
@pytest.mark.parametrize("path", ["../outside.md", "/etc/private.md", ".flaiwheel/private.md", "missing.md"])
def test_paths_confined_and_failures_sanitized(env, tool, path):
    arguments = {"reason": "Check", "evidence": "Observation"} if tool.startswith("propose") else {}
    result = json.loads(call(env, tool, path=path, **arguments))
    assert "error" in result
    assert path not in result["error"]
    env[1].watcher.push_pending.assert_not_called()


def test_unexpected_error_and_failed_push_do_not_leak(env):
    with patch("flaiwheel.server.KnowledgeLifecycle", side_effect=RuntimeError("SECRET")):
        assert json.loads(call(env, "inspect_knowledge", path="guide.md")) == {"error": "Knowledge operation failed"}
    env[1].watcher.push_pending.side_effect = RuntimeError("SECRET")
    output = call(env, "propose_knowledge_review", path="guide.md", reason="Check", evidence="Observation")
    assert "SECRET" not in output
    assert json.loads(output)["persisted"] is True
    assert json.loads(output)["push"]["status"] == "failed"
    assert len(env[2].history("guide.md")["events"]) == 1


def test_mcp_exposes_no_review_authority(env):
    tools = env[0]._tool_manager._tools
    assert not {"confirm_knowledge", "invalidate_knowledge", "review_knowledge", "auto_verify"} & tools.keys()
    for name in ("inspect_knowledge", "knowledge_history", "propose_knowledge_review"):
        assert not {"actor", "decision", "auto_verify"} & tools[name].parameters["properties"].keys()


def test_project_override_and_unknown_project(env):
    result = json.loads(call(env, "inspect_knowledge", path="guide.md", project="dummy"))
    assert result["project"] == "dummy"
    assert json.loads(call(env, "inspect_knowledge", path="guide.md", project="other")) == {
        "error": "Knowledge project unavailable"}


def test_session_observations_notice_without_migration(env):
    observations = [{"timestamp": "2020-01-01", "summary": "Old claim was true", "decisions": ["Old decision"]}]
    with patch("flaiwheel.server._load_sessions", return_value=observations), \
            patch("flaiwheel.server._save_sessions") as save:
        output = call(env, "get_recent_sessions")
    assert "historical session observations" in output
    assert "not authoritative current verified knowledge" in output
    assert "Old claim was true" in output
    assert observations == [{"timestamp": "2020-01-01", "summary": "Old claim was true", "decisions": ["Old decision"]}]
    save.assert_not_called()
