"""Behavioral contract for the not-yet-integrated read-only federation core."""
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from threading import Event
from unittest.mock import Mock

import pytest

from flaiwheel.bugfix_sharing import (
    MAX_TOP_K,
    BugfixSharing,
    LocalSearchError,
    PolicyConflict,
    SharingPolicy,
)


def hit(text="same text", source="bugfix-log/fix.md", line=1, relevance=10):
    return {"text": text, "source": source, "line_start": line,
            "line_end": line + 2, "type": "bugfix", "relevance": relevance}


@pytest.fixture
def federation(tmp_path):
    contexts = {
        name: SimpleNamespace(name=name, indexer=Mock()) for name in ("a", "b", "c")
    }
    for context in contexts.values():
        context.indexer.search.return_value = [hit()]
    registry = SimpleNamespace(all=lambda: list(contexts.values()))
    path = tmp_path / "sharing.json"
    return BugfixSharing(registry, path), contexts, registry, path


def enable(core, sources=None, destinations=None):
    return core.save_policy(enabled=True, source_opt_ins=sources or ["b"],
                            destinations=destinations or {"a": ["b"]})


def searched(contexts):
    return {name for name, context in contexts.items() if context.indexer.search.called}


def test_disabled_by_default_searches_self_without_creating_policy(federation):
    core, contexts, _, path = federation
    result = core.search("a", "failure")
    assert core.snapshot() == SharingPolicy()
    assert searched(contexts) == {"a"}
    contexts["a"].indexer.search.assert_called_once_with(
        "failure", top_k=5, type_filter="bugfix")
    assert result.results[0]["source_project"] == "a"
    assert result.results[0]["sharing"] == "local"
    assert not result.errors and not result.warnings
    assert not path.exists()


def test_opt_in_and_directional_grants_do_not_imply_transitive_access(federation):
    core, contexts, _, _ = federation
    enable(core, ["b", "c"], {"a": ["b"], "b": ["c"]})
    result = core.search("a", "failure")
    assert searched(contexts) == {"a", "b"}
    assert [row["sharing"] for row in result.results] == ["local", "shared"]
    for context in contexts.values():
        context.indexer.search.reset_mock()
    core.search("c", "failure")
    assert searched(contexts) == {"c"}


def test_disabled_policy_retains_grants_but_does_not_use_them(federation):
    core, contexts, _, _ = federation
    core.save_policy(enabled=False, source_opt_ins=["b"], destinations={"a": ["b"]})
    core.search("a", "failure")
    assert searched(contexts) == {"a"}


def test_opt_in_alone_does_not_authorize_search(federation):
    core, contexts, _, _ = federation
    core.save_policy(enabled=True, source_opt_ins=["b"], destinations={})
    core.search("a", "failure")
    assert searched(contexts) == {"a"}


def test_local_only_cannot_be_broadened_by_caller(federation):
    core, contexts, _, _ = federation
    enable(core)
    core.search("a", "failure", local_only=True)
    assert searched(contexts) == {"a"}
    with pytest.raises(TypeError):
        core.search("a", "failure", sources=["c"])
    with pytest.raises(ValueError):
        core.search("a", "failure", local_only="false")


@pytest.mark.parametrize("sources,destinations", [
    (["unknown"], {}), (["b", "b"], {}), (["b"], {"unknown": ["b"]}),
    (["b"], {"a": ["unknown"]}), (["b"], {"a": ["b", "b"]}),
    ([], {"a": ["b"]}), (["a"], {"a": ["a"]}),
    ("b", {}), (["b"], {"a": "b"}),
])
def test_save_rejects_unknown_duplicate_or_unconsented_names(federation, sources, destinations):
    core, _, _, path = federation
    with pytest.raises(ValueError):
        core.save_policy(enabled=True, source_opt_ins=sources, destinations=destinations)
    assert core.snapshot() == SharingPolicy()
    assert not path.exists()


def test_save_rejects_non_boolean_enabled(federation):
    core, _, _, _ = federation
    with pytest.raises(ValueError):
        core.save_policy(enabled=1, source_opt_ins=[], destinations={})


@pytest.mark.parametrize("top_k", [0, -1, MAX_TOP_K + 1, True, 1.5, "5", None])
def test_top_k_is_strictly_bounded_before_any_search(federation, top_k):
    core, contexts, _, _ = federation
    with pytest.raises(ValueError):
        core.search("a", "failure", top_k=top_k)
    assert not searched(contexts)


def test_unknown_destination_never_falls_back_to_default(federation):
    core, contexts, _, _ = federation
    enable(core)
    with pytest.raises(ValueError):
        core.search("unknown", "failure")
    assert not searched(contexts)


def test_rrf_interleaves_ranks_not_incomparable_relevance_and_caps_globally(federation):
    core, contexts, _, _ = federation
    enable(core)
    contexts["a"].indexer.search.return_value = [hit("a1", line=1, relevance=1),
                                                hit("a2", line=4, relevance=0)]
    contexts["b"].indexer.search.return_value = [hit("b1", line=1, relevance=99),
                                                hit("b2", line=4, relevance=100)]
    result = core.search("a", "failure", top_k=3)
    assert [row["text"] for row in result.results] == ["a1", "b1", "a2"]
    assert [row["rrf_score"] for row in result.results] == [1 / 61, 1 / 61, 1 / 62]
    for name in ("a", "b"):
        contexts[name].indexer.search.assert_called_once_with(
            "failure", top_k=3, type_filter="bugfix")


def test_dedup_only_same_project_and_location_not_text(federation):
    core, contexts, _, _ = federation
    enable(core)
    contexts["a"].indexer.search.return_value = [hit(), hit(), hit(line=8),
                                                hit(source="other.md")]
    result = core.search("a", "failure", top_k=10)
    assert len(result.results) == 4
    assert [row["source_project"] for row in result.results] == ["a", "b", "a", "a"]
    assert result.results[-1]["rrf_score"] == 1 / 63
    assert all(row["text"] == "same text" for row in result.results)


def test_missing_location_is_not_proof_of_duplicate(federation):
    core, contexts, _, _ = federation
    contexts["a"].indexer.search.return_value = [{"text": "same"}, {"text": "same"}]
    assert len(core.search("a", "failure").results) == 2


def test_search_does_not_modify_hits_policy_files_or_registry(federation):
    core, contexts, registry, path = federation
    enable(core)
    original = hit()
    original["extra"] = {"values": [1]}
    contexts["b"].indexer.search.return_value = [original]
    before = path.read_bytes()
    registry.resolve = Mock(side_effect=AssertionError("must not resolve or bind"))
    result = core.search("a", "failure")
    result.results[1]["extra"]["values"].append(2)
    assert original["extra"]["values"] == [1]
    assert "source_project" not in original
    assert path.read_bytes() == before
    registry.resolve.assert_not_called()
    for context in contexts.values():
        assert all(call[0] == "search" for call in context.indexer.method_calls)


def test_partial_failure_identifies_source_without_exception_secrets(federation):
    core, contexts, _, _ = federation
    enable(core, ["b", "c"], {"a": ["b", "c"]})
    contexts["b"].indexer.search.side_effect = RuntimeError("token=SECRET /private/path")
    result = core.search("a", "failure")
    assert [row["source_project"] for row in result.results] == ["a", "c"]
    assert result.errors[0].source_project == "b"
    assert "SECRET" not in repr(result) and "/private" not in repr(result)


def test_local_failure_never_searches_other_contexts(federation):
    core, contexts, _, _ = federation
    enable(core)
    contexts["a"].indexer.search.side_effect = RuntimeError("SECRET")
    with pytest.raises(LocalSearchError) as error:
        core.search("a", "failure")
    assert error.value.source_project == "a"
    assert "SECRET" not in str(error.value)
    assert error.value.__suppress_context__
    assert searched(contexts) == {"a"}


def test_empty_local_results_still_allow_authorized_shared_search(federation):
    core, contexts, _, _ = federation
    enable(core)
    contexts["a"].indexer.search.return_value = []
    assert core.search("a", "failure").results[0]["source_project"] == "b"


def test_save_round_trip_and_snapshot_immutability(federation):
    core, _, registry, path = federation
    before = core.snapshot()
    inputs = ["b"]
    matrix = {"a": ["b"]}
    policy = core.save_policy(enabled=True, source_opt_ins=inputs, destinations=matrix)
    inputs.append("c")
    matrix["a"].append("c")
    assert before == SharingPolicy()
    assert policy.source_opt_ins == ("b",)
    assert BugfixSharing(registry, path).snapshot() == policy
    assert json.loads(path.read_text())["destinations"] == {"a": ["b"]}
    assert not list(path.parent.glob("*.pending"))


def test_failed_atomic_replace_preserves_disk_and_snapshot(federation, monkeypatch):
    core, _, registry, path = federation
    old = enable(core)
    data = path.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr("flaiwheel.bugfix_sharing.os.replace", Mock(side_effect=OSError("failed")))
        with pytest.raises(OSError):
            core.save_policy(enabled=False, source_opt_ins=[], destinations={})
    assert core.snapshot() == old
    assert path.read_bytes() == data
    assert BugfixSharing(registry, path).snapshot() == old
    assert list(path.parent.iterdir()) == [path]


@pytest.mark.parametrize("raw", [
    "not JSON SECRET", "[]", '{"version":1}',
    '{"version":1,"enabled":true,"enabled":false,"source_opt_ins":[],"destinations":{}}',
    json.dumps({"version": 1, "enabled": True, "source_opt_ins": ["missing"], "destinations": {}}),
])
def test_corrupt_policy_fails_closed_but_local_search_warns(federation, raw):
    core, contexts, _, path = federation
    enable(core)
    path.write_text(raw)
    core.reload_policy()
    result = core.search("a", "failure")
    assert core.snapshot() == SharingPolicy()
    assert searched(contexts) == {"a"}
    assert result.warnings and "SECRET" not in repr(result)
    enable(core)
    assert not core.search("a", "failure").warnings


def test_unreadable_policy_warns_without_raising(federation, monkeypatch):
    core, _, _, _ = federation
    with monkeypatch.context() as patch:
        patch.setattr("pathlib.Path.read_text", Mock(side_effect=PermissionError("SECRET")))
        core.reload_policy()
    assert core.search("a", "failure").warnings


def test_runtime_removed_source_is_not_searched(federation):
    core, contexts, _, _ = federation
    enable(core)
    removed = contexts.pop("b")
    assert len(core.search("a", "failure").results) == 1
    removed.indexer.search.assert_not_called()


def test_prune_before_removal_prevents_reused_name_inheriting_any_grants(federation):
    core, contexts, registry, path = federation
    enable(core, ["a", "b", "c"], {"a": ["b"], "b": ["c"], "c": ["b"]})
    core.prune_project("b")
    del contexts["b"]
    contexts["b"] = SimpleNamespace(name="b", indexer=Mock())
    contexts["b"].indexer.search.return_value = [hit()]
    reloaded = BugfixSharing(registry, path)
    assert "b" not in reloaded.snapshot().source_opt_ins
    assert "b" not in dict(reloaded.snapshot().destinations)
    reloaded.search("a", "failure")
    assert searched(contexts) == {"a"}
    assert [row["source_project"] for row in reloaded.search("b", "failure").results] == ["b"]


def test_maximum_top_k_is_accepted_and_still_caps_indexer_output(federation):
    core, contexts, _, _ = federation
    contexts["a"].indexer.search.return_value = [hit(line=i * 3 + 1)
                                                for i in range(MAX_TOP_K + 10)]
    assert len(core.search("a", "failure", top_k=MAX_TOP_K).results) == MAX_TOP_K


def test_invalid_shared_response_is_a_partial_error(federation):
    core, contexts, _, _ = federation
    enable(core)
    contexts["b"].indexer.search.return_value = ["SECRET"]
    result = core.search("a", "failure")
    assert len(result.results) == 1
    assert result.errors[0].source_project == "b"
    assert "SECRET" not in repr(result)


def test_invalid_local_response_does_not_fall_back(federation):
    core, contexts, _, _ = federation
    enable(core)
    contexts["a"].indexer.search.return_value = None
    with pytest.raises(LocalSearchError):
        core.search("a", "failure")
    assert searched(contexts) == {"a"}


def test_prune_failure_is_visible_and_preserves_grants(federation, monkeypatch):
    core, _, _, path = federation
    old = enable(core)
    data = path.read_bytes()
    monkeypatch.setattr("flaiwheel.bugfix_sharing.os.replace", Mock(side_effect=OSError("failed")))
    with pytest.raises(OSError):
        core.prune_project("b")
    assert core.snapshot() == old
    assert path.read_bytes() == data


def test_policy_and_context_capture_cannot_interleave_with_prune_and_name_reuse(federation):
    core, contexts, registry, _ = federation
    enable(core)
    original = contexts["b"]
    replacement = SimpleNamespace(name="b", indexer=Mock())
    replacement.indexer.search.return_value = [hit("new project")]
    capturing, resume, pruning = Event(), Event(), Event()

    def capture():
        capturing.set()
        assert resume.wait(5)
        return list(contexts.values())

    registry.all = capture

    def remove_and_recreate():
        pruning.set()
        core.prune_project("b")
        contexts["b"] = replacement

    with ThreadPoolExecutor(max_workers=2) as executor:
        search = executor.submit(core.search, "a", "failure")
        assert capturing.wait(5)
        removal = executor.submit(remove_and_recreate)
        assert pruning.wait(5)
        try:
            # Capture must hold the same lock used by pruning, not merely read
            # the policy before looking up mutable name-based identities.
            assert not core._lock.acquire(blocking=False)
        finally:
            resume.set()
        result = search.result(timeout=5)
        removal.result(timeout=5)
    assert result.results[1]["source_project"] == "b"
    original.indexer.search.assert_called_once()
    replacement.indexer.search.assert_not_called()


def test_concurrent_updates_and_search_use_whole_policy_snapshots(federation):
    core, _, registry, path = federation

    def update(index):
        source = "b" if index % 2 else "c"
        core.save_policy(enabled=True, source_opt_ins=[source], destinations={"a": [source]})
        result = core.search("a", "failure")
        assert len(result.results) == 2
        assert result.results[1]["source_project"] in {"b", "c"}
        snapshot = core.snapshot()
        assert dict(snapshot.destinations)["a"] == snapshot.source_opt_ins

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(update, range(40)))
    assert BugfixSharing(registry, path).snapshot() == core.snapshot()
    assert list(path.parent.iterdir()) == [path]


def test_revision_survives_reload_and_canonical_input_order(federation):
    core, _, registry, path = federation
    initial = core.snapshot().revision
    policy = core.save_policy(enabled=True, source_opt_ins=["c", "b"],
                              destinations={"b": ["c"], "a": ["c", "b"]},
                              expected_revision=initial)
    assert len(policy.revision) == 64
    assert policy.revision != initial
    assert BugfixSharing(registry, path).snapshot().revision == policy.revision
    reordered = core.save_policy(enabled=True, source_opt_ins=["b", "c"],
                                 destinations={"a": ["b", "c"], "b": ["c"]},
                                 expected_revision=policy.revision)
    assert reordered.revision == policy.revision
    assert set(json.loads(path.read_text())) == {"version", "enabled", "source_opt_ins", "destinations"}


def test_stale_revision_cannot_restore_revoked_grants_or_pruned_project(federation):
    core, _, _, path = federation
    granted = enable(core)
    revoked = core.prune_project("b")
    assert revoked.revision != granted.revision
    before = path.read_bytes()
    with pytest.raises(PolicyConflict):
        core.save_policy(enabled=False, source_opt_ins=["b"], destinations={"a": ["b"]},
                         expected_revision=granted.revision)
    assert path.read_bytes() == before
    assert core.snapshot() == revoked


def test_concurrent_same_revision_writers_have_exactly_one_winner(federation):
    core, _, _, path = federation
    revision = core.snapshot().revision

    def write(source):
        try:
            core.save_policy(enabled=True, source_opt_ins=[source],
                             destinations={"a": [source]}, expected_revision=revision)
            return "saved"
        except PolicyConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(write, ["b", "c"]))
    assert sorted(results) == ["conflict", "saved"]
    assert json.loads(path.read_text())["source_opt_ins"] == list(core.snapshot().source_opt_ins)
