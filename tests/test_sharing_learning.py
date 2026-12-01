"""Per-project learning merges, compatibility migration, and independent source authority."""
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from flaiwheel.bugfix_sharing import BugfixSharing, PolicyConflict
from tests.test_bugfix_sharing import federation, searched
from tests.test_sharing_api import ADMIN, AUTH, api, put, search


def learning(api, project="a"):
    return api.client.get("/api/bugfix-learning", params={"project": project}, headers=AUTH)


def save(api, read_from, *, project="a", revision=None, headers=ADMIN, **extra):
    body = {"expected_revision": revision or api.sharing.snapshot().revision,
            "read_from": read_from, **extra}
    return api.client.put("/api/bugfix-learning", params={"project": project},
                          json=body, headers=headers)


def test_learning_default_does_not_read_or_mutate_and_explains_unavailable_sources(api):
    response = learning(api)
    assert response.status_code == 200
    value = response.json()
    assert value["project"] == "a"
    assert value["read_from"] == []
    assert value["allow_as_source"] is False
    assert [source["project"] for source in value["available_sources"]] == ["b", "c"]
    assert all(not source["available"] and not source["selected"] and source["reason"]
               for source in value["available_sources"])
    assert len(value["overview"]) == 3
    assert value["migration_notice"] is None
    assert not api.path.exists()
    assert not any(context.indexer.search.called for context in api.contexts.values())
    assert api.registry.active == "c"
    assert api.client.get("/api/bugfix-learning").status_code == 401
    assert api.client.get("/api/bugfix-learning", headers=AUTH).status_code == 422
    assert learning(api, "missing").status_code == 400


def test_checklist_activates_on_save_and_last_empty_selection_disables(api):
    assert save(api, [], project="b", allow_as_source=True).status_code == 200
    assert api.sharing.snapshot().enabled is False
    saved = save(api, ["b"]).json()
    assert saved["read_from"] == ["b"]
    assert api.sharing.snapshot().enabled is True
    assert [hit["source_project"] for hit in search(api).json()["results"]] == ["a", "b"]
    assert not api.sharing.snapshot().paused_destinations
    assert save(api, []).json()["read_from"] == []
    assert api.sharing.snapshot().enabled is False
    assert api.sharing.snapshot().source_opt_ins == ("b",)
    assert json.loads(api.path.read_text())["version"] == 2
    assert BugfixSharing(api.registry, api.path).snapshot() == api.sharing.snapshot()


def test_current_save_preserves_unrelated_active_destinations_and_source_opt_ins(api):
    put(api, {"enabled": True, "source_opt_ins": ["a", "b", "c"],
              "destinations": {"a": ["b"], "b": ["c"], "c": ["a"]}})
    assert save(api, ["c"]).status_code == 200
    value = api.sharing.snapshot()
    assert dict(value.destinations) == {"a": ("c",), "b": ("c",), "c": ("a",)}
    assert value.source_opt_ins == ("a", "b", "c")
    assert save(api, []).status_code == 200
    assert dict(api.sharing.snapshot().destinations) == {"b": ("c",), "c": ("a",)}
    assert api.sharing.snapshot().enabled is True


@pytest.mark.parametrize("selection", [[], ["c"]])
def test_legacy_disabled_grants_migrate_without_resuming_other_destinations(api, selection):
    put(api, {"enabled": False, "source_opt_ins": ["a", "b", "c"],
              "destinations": {"a": ["b"], "b": ["c"], "c": ["a"]}})
    before = api.path.read_bytes()
    initial = learning(api).json()
    assert initial["read_from"] == []
    assert initial["migration_notice"]
    assert initial["overview"][0]["paused_read_from"] == ["b"]
    assert api.path.read_bytes() == before
    assert save(api, selection).status_code == 200
    policy = api.sharing.snapshot()
    assert policy.enabled is bool(selection)
    assert policy.paused_destinations == ("b", "c")
    assert dict(policy.destinations)["b"] == ("c",)
    assert dict(policy.destinations)["c"] == ("a",)
    for destination in ("b", "c"):
        api.sharing.search(destination, "fix")
    api.contexts["a"].indexer.search.assert_not_called()
    assert api.contexts["b"].indexer.search.call_count == 1
    assert api.contexts["c"].indexer.search.call_count == 1
    reloaded = BugfixSharing(api.registry, api.path)
    assert reloaded.snapshot() == policy
    assert api.client.get("/api/bugfix-sharing", headers=AUTH).json()["paused_destinations"] == ["b", "c"]
    assert learning(api, "b").json()["read_from"] == []
    assert save(api, ["c"], project="b").status_code == 200
    assert api.sharing.snapshot().paused_destinations == ("c",)


def test_legacy_full_policy_write_does_not_resume_individual_pauses(api):
    put(api, {"enabled": False, "source_opt_ins": ["b", "c"],
              "destinations": {"a": ["b"], "b": ["c"]}})
    save(api, ["b"])
    assert put(api, {"enabled": True, "source_opt_ins": ["b", "c"],
                     "destinations": {"a": ["b"], "b": ["c"]}}).status_code == 200
    assert api.sharing.snapshot().paused_destinations == ("b",)
    assert learning(api, "b").json()["read_from"] == []
    assert put(api, {"enabled": False, "source_opt_ins": ["b", "c"],
                     "destinations": {"a": ["b"], "b": ["c"]}}).status_code == 200
    assert api.sharing.snapshot().enabled is False
    assert api.sharing.snapshot().paused_destinations == ("a", "b")


def test_sources_are_independent_revoke_removes_grants_without_restoration(api):
    original = api.sharing.snapshot()
    assert save(api, ["b"]).status_code == 400
    assert save(api, ["b"], allow_as_source=True).status_code == 400
    assert api.sharing.snapshot() == original
    assert save(api, [], project="b", allow_as_source=True).status_code == 200
    assert save(api, ["b"]).status_code == 200
    assert save(api, [], project="b", allow_as_source=False).status_code == 200
    assert learning(api).json()["read_from"] == []
    assert save(api, ["b"]).status_code == 400
    assert save(api, [], project="b", allow_as_source=True).status_code == 200
    assert learning(api).json()["read_from"] == []
    assert api.sharing.snapshot().enabled is False


def test_newly_opted_in_sources_never_automatically_selected_and_no_transitivity(api):
    save(api, [], project="b", allow_as_source=True)
    save(api, ["b"])
    save(api, [], project="c", allow_as_source=True)
    save(api, ["c"], project="b")
    assert learning(api).json()["read_from"] == ["b"]
    api.sharing.search("a", "fix")
    assert searched(api.contexts) == {"a", "b"}
    assert api.sharing.snapshot().source_opt_ins == ("b", "c")


def test_new_registered_project_is_never_inherited_into_old_checklist(api):
    save(api, [], project="b", allow_as_source=True)
    save(api, ["b"])
    api.contexts["new-project"] = SimpleNamespace(name="new-project", indexer=Mock())
    before = learning(api).json()
    entry = next(source for source in before["available_sources"] if source["project"] == "new-project")
    assert entry["available"] is False and entry["selected"] is False
    assert save(api, [], project="new-project", allow_as_source=True).status_code == 200
    after = learning(api).json()
    entry = next(source for source in after["available_sources"] if source["project"] == "new-project")
    assert entry["available"] is True and entry["selected"] is False
    assert after["read_from"] == ["b"]
    api.sharing.search("a", "fix")
    api.contexts["new-project"].indexer.search.assert_not_called()


def test_stale_source_revocation_conflicts_without_retry_or_file_changes(api):
    save(api, [], project="b", allow_as_source=True)
    loaded = learning(api).json()
    save(api, [], project="b", allow_as_source=False)
    before = api.path.read_bytes()
    assert save(api, ["b"], revision=loaded["revision"]).status_code == 409
    assert api.path.read_bytes() == before
    assert api.sharing.snapshot().source_opt_ins == ()
    assert api.sharing.snapshot().enabled is False


@pytest.mark.parametrize("headers", [{}, AUTH, {"Authorization": "Basic wrong"}])
def test_learning_mutations_require_same_basic_admin_dependency(api, headers):
    assert save(api, [], headers=headers).status_code == 403
    assert not api.path.exists()


def test_overpermissive_admin_dependency_cannot_allow_bearer_learning_write(api):
    api.app.dependency_overrides[api.admin] = lambda: "admin"
    assert save(api, [], headers=AUTH).status_code == 403
    assert not api.path.exists()


@pytest.mark.parametrize("changes", [
    {"read_from": "b"}, {"read_from": [1]}, {"allow_as_source": "true"},
    {"expected_revision": ""}, {"enabled": True}, {"source_opt_ins": ["b"]},
    {"destinations": {"a": ["b"]}}, {"token": "SECRET_INPUT"},
])
def test_learning_strict_schema_cannot_broaden_authority_or_reflect_input(api, changes):
    result = save(api, [], **changes) if "read_from" not in changes else api.client.put(
        "/api/bugfix-learning?project=a", headers=ADMIN,
        json={"expected_revision": api.sharing.snapshot().revision, **changes})
    assert result.status_code == 422
    assert "SECRET_INPUT" not in result.text
    assert not api.path.exists()


@pytest.mark.parametrize("selection", [["unknown"], ["a"], ["b", "b"]])
def test_learning_rejects_unknown_self_and_duplicate_sources(api, selection):
    save(api, [], project="b", allow_as_source=True)
    before = api.path.read_bytes()
    assert save(api, selection).status_code == 400
    assert api.path.read_bytes() == before


def test_learning_failed_persistence_retains_snapshot_and_sanitizes_errors(api, monkeypatch):
    save(api, [], project="b", allow_as_source=True)
    before = api.path.read_bytes()
    policy = api.sharing.snapshot()

    def fail(*args):
        raise OSError("PRIVATE_TOKEN /private/config")

    monkeypatch.setattr("flaiwheel.bugfix_sharing.os.replace", fail)
    response = save(api, ["b"])
    assert response.status_code == 500
    assert "PRIVATE_TOKEN" not in response.text
    assert api.path.read_bytes() == before
    assert api.sharing.snapshot() == policy
    assert list(api.path.parent.iterdir()) == [api.path]


def test_concurrent_learning_merges_compare_revision_inside_lock(federation):
    core, _, _, _ = federation
    policy = core.save_policy(enabled=True, source_opt_ins=["b", "c"], destinations={})

    def update(destination):
        try:
            core.save_learning(destination, read_from=["c"], expected_revision=policy.revision)
            return "saved"
        except PolicyConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(update, ["a", "b"])) == ["conflict", "saved"]
    assert len(core.snapshot().destinations) == 1


@pytest.mark.parametrize("changes", [
    {"enabled": False}, {"version": 3}, {"paused_destinations": ["missing"]},
    {"paused_destinations": ["b"]}, {"paused_destinations": ["a", "a"]},
])
def test_invalid_version2_pause_schema_fails_closed(federation, changes):
    core, contexts, _, path = federation
    data = {"version": 2, "enabled": True, "source_opt_ins": ["b"],
            "destinations": {"a": ["b"]}, "paused_destinations": []}
    path.write_text(json.dumps({**data, **changes}))
    core.reload_policy()
    result = core.search("a", "fix")
    assert result.warnings
    assert searched(contexts) == {"a"}


def test_version2_pruning_recomputes_enabled_and_removes_pauses(federation):
    core, _, registry, path = federation
    core.save_policy(enabled=False, source_opt_ins=["b", "c"],
                     destinations={"a": ["b"], "b": ["c"]})
    core.save_learning("a", read_from=["b"], expected_revision=core.snapshot().revision)
    core.prune_project("b")
    assert core.snapshot().enabled is False
    assert core.snapshot().paused_destinations == ()
    assert core.snapshot().source_opt_ins == ("c",)
    assert BugfixSharing(registry, path).snapshot() == core.snapshot()
