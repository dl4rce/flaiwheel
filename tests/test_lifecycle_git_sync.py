"""Lifecycle sidecars traverse real Git commits and a disposable local bare remote.

No external provider, embedding model, or Docker service is involved. Secret
scanning is disabled only for these generated, credential-free test documents.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
from types import SimpleNamespace
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from flaiwheel.config import Config
from flaiwheel.health import HealthTracker
from flaiwheel.knowledge_api import create_knowledge_router
from flaiwheel.knowledge_lifecycle import AuthenticatedHuman, KnowledgeLifecycle
from flaiwheel.watcher import GitWatcher


pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def git(repo, *args):
    location = (["--git-dir", str(repo)] if (Path(repo) / "HEAD").is_file()
                else ["-C", str(repo)])
    result = subprocess.run(
        ["git", *location, *args], capture_output=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr.decode()
    return result.stdout


@pytest.fixture(params=["", "docs"])
def repository(request, monkeypatch):
    root = Path.cwd() / (".lifecycle-git-test-" + uuid.uuid4().hex)
    root.mkdir()
    # Ignore machine-wide Git settings/ignores and credentials, not repo rules.
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    try:
        remote = root / "remote.git"
        git(root, "init", "--bare", "--template=", "-b", "main", str(remote))
        seed = root / "seed"
        git(root, "init", "--template=", "-b", "main", str(seed))
        git(seed, "config", "user.name", "Lifecycle test")
        git(seed, "config", "user.email", "lifecycle@flaiwheel.local")
        docs = seed / request.param
        docs.mkdir(exist_ok=True)
        original = b"---\nid: generated-guide\nstatus: active\n---\n# Generated guide\nLocal test observation.\n"
        (docs / "guide.md").write_bytes(original)
        (seed / ".gitignore").write_text("*.pending\n", encoding="utf-8")
        git(seed, "add", ".")
        git(seed, "commit", "-m", "Seed generated lifecycle document")
        git(seed, "remote", "add", "origin", str(remote))
        git(seed, "push", "-u", "origin", "main")

        clone = root / "writer"
        config = Config(
            _env_file=None, docs_path=str(clone), git_repo_url=str(remote),
            git_branch="main", git_auto_push=True, git_token="",
            git_username="", git_provider="auto", git_docs_subpath="",
            gitleaks_mode="off",
        )
        lock = threading.Lock()
        health = HealthTracker()
        watcher = GitWatcher(config, indexer=SimpleNamespace(), index_lock=lock, health=health)
        assert watcher.clone_if_needed()
        config.docs_path = str(clone / request.param)
        yield SimpleNamespace(
            root=root, remote=remote, seed=seed, clone=clone,
            docs=Path(config.docs_path), subpath=request.param,
            original=original, watcher=watcher, health=health,
            merged_config=config, index_lock=lock,
        )
    finally:
        shutil.rmtree(root)


def review(core, decision):
    snapshot = core.read_document("guide.md")
    return core.review(
        "guide.md", snapshot["revision"], decision,
        AuthenticatedHuman("local-test-reviewer"), "Read generated source",
        expected_review_heads=snapshot["review_heads"],
    )


def event_path(repo, event):
    return (Path(repo.subpath) / ".flaiwheel" / "knowledge-reviews" /
            (event["id"] + ".json")).as_posix()


def assert_remote_event(repo, event):
    path = event_path(repo, event)
    remote_paths = git(repo.remote, "ls-tree", "-r", "--name-only", "main").decode().splitlines()
    assert path in remote_paths, remote_paths
    raw = git(repo.remote, "show", "refs/heads/main:" + path)
    assert json.loads(raw) == event
    assert raw == (repo.clone / path).read_bytes()
    assert path in git(repo.remote, "show", "--format=", "--name-only", "main").decode().splitlines()
    assert git(repo.clone, "rev-parse", "HEAD") == git(repo.remote, "rev-parse", "main")
    assert git(repo.clone, "status", "--porcelain") == b""
    source = (Path(repo.subpath) / "guide.md").as_posix()
    assert git(repo.remote, "show", "main:" + source) == repo.original
    assert (repo.docs / "guide.md").read_bytes() == repo.original
    assert (repo.seed / source).read_bytes() == repo.original


def fresh_catalog(repo):
    destination = repo.root / ("reader-" + uuid.uuid4().hex)
    git(repo.root, "clone", "--branch", "main", str(repo.remote), str(destination))
    return KnowledgeLifecycle(destination / repo.subpath)


@pytest.mark.parametrize("decision", ["verify", "outdated"])
def test_review_sidecar_push_and_reclone_preserve_decision(repository, decision):
    repo = repository
    core = KnowledgeLifecycle(repo.docs)
    event = review(core, decision)

    result = repo.watcher.push_pending()

    assert result["status"] == "ok", result
    assert result["error"] is None
    assert result["files"] > 0
    assert_remote_event(repo, event)
    restored = fresh_catalog(repo)
    assert restored.history("guide.md")["events"] == [event]
    document = restored.inspect_document("guide.md")
    if decision == "verify":
        assert document["verification"] == "verified"
        assert document["lifecycle"] == "active"
        assert [d["path"] for d in restored.list_documents(verified_only=True)] == ["guide.md"]
    else:
        assert document["lifecycle"] == "deprecated"
        assert not restored.eligible(document)
        assert restored.list_documents() == []
        assert [d["path"] for d in restored.list_documents(current_only=False)] == ["guide.md"]


def test_proposal_sidecar_push_survives_reclone_without_invalidating_source(repository):
    repo = repository
    core = KnowledgeLifecycle(repo.docs)
    verified = review(core, "verify")
    assert repo.watcher.push_pending()["status"] == "ok"
    assert_remote_event(repo, verified)
    proposal = core.propose_review("guide.md", "Recheck generated observation", "Local test evidence")

    result = repo.watcher.push_pending()

    assert result["status"] == "ok", result
    assert_remote_event(repo, proposal)
    restored = fresh_catalog(repo)
    assert {e["id"] for e in restored.history("guide.md")["events"]} == {
        verified["id"], proposal["id"],
    }
    document = restored.inspect_document("guide.md")
    assert document["verification"] == "needs_review"
    assert document["lifecycle"] == "active"
    assert document["proposals"] == [proposal]
    assert restored.eligible(document)
    assert not restored.eligible(document, verified_only=True)


def test_failed_real_push_keeps_review_persisted_and_reports_failure(repository):
    repo = repository
    remote_before = git(repo.remote, "rev-parse", "main")
    # Use an unreachable local push destination; no Git subprocess is mocked.
    git(repo.clone, "remote", "set-url", "--push", "origin", str(repo.root / "missing.git"))
    app = FastAPI()
    app.include_router(create_knowledge_router(
        SimpleNamespace(get=lambda name: repo if name == "local" else None),
        lambda: "local-test-reviewer", lambda: "local-test-reader",
    ))
    with TestClient(app) as client:
        snapshot = client.get(
            "/api/knowledge/document", params={"project": "local", "path": "guide.md"},
        ).json()["document"]
        response = client.post("/api/knowledge/reviews?project=local", json={
            "path": "guide.md", "expected_revision": snapshot["revision"],
            "expected_review_heads": snapshot["review_heads"],
            "decision": "outdated", "reason": "Generated observation invalidated",
        })
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["persisted"] is True
    assert result["push"]["status"] == "failed"
    assert result["push"]["error"]
    assert repo.health.status["last_push_ok"] is False
    event = result["event"]
    core = KnowledgeLifecycle(repo.docs)
    assert core.history("guide.md")["events"] == [event]
    assert core.inspect_document("guide.md")["lifecycle"] == "deprecated"
    assert json.loads(git(repo.clone, "show", "HEAD:" + event_path(repo, event))) == event
    assert git(repo.clone, "status", "--porcelain") == b""
    assert git(repo.remote, "rev-parse", "main") == remote_before
    assert git(repo.remote, "ls-tree", "-r", "--name-only", "main", "--", event_path(repo, event)) == b""
    assert fresh_catalog(repo).inspect_document("guide.md")["verification"] == "unverified"
    assert (repo.docs / "guide.md").read_bytes() == repo.original

    git(repo.clone, "remote", "set-url", "--push", "origin", str(repo.remote))
    retry = repo.watcher.push_pending()
    assert retry["status"] == "ok", retry
    assert_remote_event(repo, event)
    assert fresh_catalog(repo).inspect_document("guide.md")["lifecycle"] == "deprecated"
