"""Registry ownership and removal contracts for the shared bugfix policy."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest

from flaiwheel import project
from flaiwheel.bugfix_sharing import BugfixSharing, PolicyConflict
from flaiwheel.config import Config
from flaiwheel.project import ProjectConfig, ProjectRegistry


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.setattr(project, "DocsIndexer", Mock(side_effect=lambda *a, **kw: Mock()))
    monkeypatch.setattr(project, "GitWatcher", Mock(side_effect=lambda *a, **kw: Mock()))
    monkeypatch.setattr(project, "PROJECTS_FILE", tmp_path / "projects.json")
    return ProjectRegistry(Config(
        docs_path=str(tmp_path / "docs"),
        vectorstore_path=str(tmp_path / "vectorstore"),
    ))


def add(registry, name):
    return registry.add(ProjectConfig(
        name=name, docs_path=str(registry.global_config.docs_path + "/" + name),
    ), start_watcher=False)


def grant(registry):
    return registry.bugfix_sharing.save_policy(
        enabled=True, source_opt_ins=["source"],
        destinations={"destination": ["source"], "source": []},
    )


def policy_path(registry):
    return Path(registry.global_config.vectorstore_path).parent / "bugfix-sharing.json"


def test_lazy_service_loads_persisted_policy_after_registration(registry):
    policy_path(registry).write_text(json.dumps({
        "version": 1, "enabled": True, "source_opt_ins": ["source"],
        "destinations": {"destination": ["source"]},
    }))
    assert registry._bugfix_sharing is None
    add(registry, "source")
    add(registry, "destination")
    assert registry._bugfix_sharing is None
    service = registry.bugfix_sharing
    assert isinstance(service, BugfixSharing)
    assert service.snapshot().enabled
    assert dict(service.snapshot().destinations) == {"destination": ("source",)}
    assert service._path == policy_path(registry)
    assert registry.bugfix_sharing is service


def test_concurrent_first_access_constructs_once_without_registry_deadlock(registry, monkeypatch):
    add(registry, "source")
    constructor = Mock(wraps=BugfixSharing)
    monkeypatch.setattr(project, "BugfixSharing", constructor)
    barrier = threading.Barrier(8)

    def access():
        barrier.wait(timeout=5)
        return registry.bugfix_sharing

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(access) for _ in range(8)]
        services = [future.result(timeout=5) for future in futures]
    assert all(service is services[0] for service in services)
    constructor.assert_called_once()


@pytest.mark.parametrize("name", ["source", "destination"])
def test_remove_prunes_before_name_reuse_and_restart(registry, name):
    contexts = {name: add(registry, name) for name in ("source", "destination")}
    original = grant(registry)
    service = registry.bugfix_sharing
    assert registry.remove(name) is True
    contexts[name].watcher.stop.assert_called_once()
    replacement = add(registry, name)
    assert replacement is not contexts[name]
    assert registry.bugfix_sharing is service
    pruned = service.snapshot()
    assert pruned.revision != original.revision
    assert name not in pruned.source_opt_ins
    assert name not in dict(pruned.destinations)
    assert all(name not in sources for _, sources in pruned.destinations)
    assert BugfixSharing(registry, policy_path(registry)).snapshot() == pruned
    with pytest.raises(PolicyConflict):
        service.save_policy(enabled=True, source_opt_ins=["source"],
                            destinations={"destination": ["source"]},
                            expected_revision=original.revision)


def test_remove_initializes_unread_persisted_policy_before_pruning(registry):
    add(registry, "source")
    add(registry, "destination")
    policy_path(registry).write_text(json.dumps({
        "version": 1, "enabled": True, "source_opt_ins": ["source"],
        "destinations": {"destination": ["source"]},
    }))
    assert registry._bugfix_sharing is None
    assert registry.remove("source") is True
    add(registry, "source")
    assert registry.bugfix_sharing.snapshot().source_opt_ins == ()
    assert dict(registry.bugfix_sharing.snapshot().destinations) == {"destination": ()}


def test_prune_failure_leaves_registry_watcher_and_policy_unchanged(registry, monkeypatch):
    source = add(registry, "source")
    add(registry, "destination")
    original = grant(registry)
    persisted = policy_path(registry).read_bytes()
    monkeypatch.setattr(registry.bugfix_sharing, "_persist", Mock(side_effect=OSError("disk")))
    with pytest.raises(OSError, match="disk"):
        registry.remove("source")
    assert registry.get("source") is source
    source.watcher.stop.assert_not_called()
    assert registry.bugfix_sharing.snapshot() == original
    assert policy_path(registry).read_bytes() == persisted


def test_remove_holds_policy_lock_through_registry_removal(registry, monkeypatch):
    add(registry, "source")
    add(registry, "destination")
    grant(registry)
    service = registry.bugfix_sharing
    pruned = threading.Event()
    release = threading.Event()
    acquired = threading.Event()
    original = service.prune_project

    def pause_after_prune(name):
        result = original(name)
        pruned.set()
        assert release.wait(timeout=5)
        return result

    def observe():
        with service._lock:
            acquired.set()
            return registry.get("source")

    monkeypatch.setattr(service, "prune_project", pause_after_prune)
    with ThreadPoolExecutor(max_workers=2) as pool:
        removal = pool.submit(registry.remove, "source")
        try:
            assert pruned.wait(timeout=5)
            observation = pool.submit(observe)
            assert not acquired.wait(timeout=0.1)
        finally:
            release.set()
        assert removal.result(timeout=5) is True
        assert observation.result(timeout=5) is None


def test_missing_remove_is_noop_and_project_metadata_excludes_service(registry):
    assert registry.remove("missing") is False
    assert registry._bugfix_sharing is None
    assert not policy_path(registry).exists()
    add(registry, "source")
    registry.bugfix_sharing
    registry.save()
    metadata = json.loads(project.PROJECTS_FILE.read_text())
    assert len(metadata) == 1
    assert set(metadata[0]) == set(ProjectConfig.model_fields)
    assert "bugfix_sharing" not in metadata[0]
