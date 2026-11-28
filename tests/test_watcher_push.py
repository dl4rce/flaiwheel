"""GitWatcher push reporting + gitleaks gate against a real temp git repo.

Regression cover for the 2026-08-19 incident where push_pending() returned
None, swallowed every exception, and the MCP layer reported success derived
from configuration rather than outcome.
"""
import shutil
import subprocess
import threading
from unittest.mock import MagicMock

import pytest

from flaiwheel.config import Config
from flaiwheel.health import HealthTracker
from flaiwheel.watcher import GitWatcher


def _git_available() -> bool:
    return shutil.which("git") is not None


def _gitleaks_available() -> bool:
    return shutil.which("gitleaks") is not None


pytestmark = pytest.mark.skipif(not _git_available(), reason="git not installed")

# A syntactically valid but entirely fictitious GitHub PAT, assembled at runtime
# so this test file does not itself trip secret scanners in CI.
FAKE_PAT = "ghp_" + "a1B2c3D4e5F6g7H8i9J0kLmNoPqRsTuVwXyZ12"


def _run(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args],
                   capture_output=True, check=True, timeout=20)


def _make_watcher(docs_path, health=None, **cfg_kwargs) -> GitWatcher:
    cfg_kwargs.setdefault("git_auto_push", True)
    cfg = Config(
        docs_path=str(docs_path),
        git_repo_url="https://example.invalid/repo.git",
        **cfg_kwargs,
    )
    return GitWatcher(
        cfg,
        indexer=MagicMock(),
        index_lock=threading.Lock(),
        health=health,
    )


@pytest.fixture
def repo(tmp_path):
    """Local repo with a bare 'remote' so push actually succeeds."""
    remote = tmp_path / "remote.git"
    _run(tmp_path, "init", "--bare", "-b", "main", str(remote))

    r = tmp_path / "docs"
    r.mkdir()
    _run(r, "init", "-b", "main")
    _run(r, "config", "user.email", "test@flaiwheel.local")
    _run(r, "config", "user.name", "test")
    _run(r, "remote", "add", "origin", str(remote))
    (r / "note.md").write_text("first\n")
    _run(r, "add", "note.md")
    _run(r, "commit", "-m", "Add note")
    _run(r, "push", "-u", "origin", "main")
    return r


def test_push_disabled_reports_disabled(repo):
    w = _make_watcher(repo, git_auto_push=False)
    assert w.push_pending()["status"] == "disabled"


def test_push_noop_when_nothing_changed(repo):
    w = _make_watcher(repo, gitleaks_mode="off")
    assert w.push_pending()["status"] == "noop"


def test_push_stages_dotfile_modified_in_worktree(repo):
    """Regression: `status.stdout.strip()` ate the leading status space of the
    FIRST porcelain line, so line[3:] truncated that filename's first char.
    A modified `.flaiwheel/telemetry.json` became `flaiwheel/telemetry.json`
    and `git add` failed with 'pathspec did not match any files'."""
    dotdir = repo / ".flaiwheel"
    dotdir.mkdir()
    (dotdir / "telemetry.json").write_text('{"a": 1}\n')
    _run(repo, "add", ".flaiwheel/telemetry.json")
    _run(repo, "commit", "-m", "add telemetry")
    _run(repo, "push", "origin", "main")

    # Modify in worktree -> porcelain reports " M .flaiwheel/telemetry.json"
    (dotdir / "telemetry.json").write_text('{"a": 2}\n')

    w = _make_watcher(repo, gitleaks_mode="off")
    result = w.push_pending()

    assert result["status"] == "ok", result
    assert result["files"] == 1
    committed = subprocess.run(
        ["git", "-C", str(repo), "show", "--name-only", "--format=", "HEAD"],
        capture_output=True, text=True, timeout=10,
    ).stdout
    assert ".flaiwheel/telemetry.json" in committed


def test_push_stages_renamed_file(repo):
    """Renames are reported as 'old -> new'; the new path must be staged."""
    _run(repo, "mv", "note.md", "renamed.md")

    w = _make_watcher(repo, gitleaks_mode="off")
    result = w.push_pending()

    assert result["status"] == "ok", result
    committed = subprocess.run(
        ["git", "-C", str(repo), "show", "--name-only", "--format=", "HEAD"],
        capture_output=True, text=True, timeout=10,
    ).stdout
    assert "renamed.md" in committed


def test_push_ok_reports_files(repo):
    health = HealthTracker()
    w = _make_watcher(repo, health=health, gitleaks_mode="off")
    (repo / "new.md").write_text("content\n")

    result = w.push_pending()

    assert result["status"] == "ok"
    assert result["files"] == 1
    assert result["error"] is None
    assert health.status["last_push_ok"] is True


def test_failed_push_retries_with_backoff_and_recovers(repo, tmp_path, monkeypatch):
    health = HealthTracker()
    w = _make_watcher(repo, health=health, gitleaks_mode="off", git_sync_interval=10)
    clock = [100.0]
    monkeypatch.setattr("flaiwheel.watcher.time.monotonic", lambda: clock[0])
    _run(repo, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    (repo / "new.md").write_text("content\n")

    for _ in range(3):
        assert w.push_pending()["status"] == "failed"
    assert health.status["push_failures_consecutive"] == 3
    assert health.status["next_push_retry_at"] is not None
    assert "deferred" in w.push_pending()["error"]
    assert health.status["push_failures_consecutive"] == 3

    # New writes are committed locally, but must not bypass the push cooldown.
    (repo / "another.md").write_text("more\n")
    assert "deferred" in w.push_pending()["error"]
    assert not subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],
                              capture_output=True, text=True, check=True).stdout
    _run(repo, "remote", "set-url", "origin", str(tmp_path / "remote.git"))
    clock[0] += 20
    assert w.push_pending()["status"] == "ok"
    assert health.status["push_failures_consecutive"] == 0
    assert health.status["next_push_retry_at"] is None
    assert subprocess.run(["git", "-C", str(repo), "rev-list", "--count", "@{u}..HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip() == "0"


@pytest.mark.skipif(not _gitleaks_available(), reason="gitleaks not installed")
def test_pending_manual_commit_with_secret_is_not_pushed(repo):
    (repo / "leak.md").write_text(f"export GITHUB_TOKEN={FAKE_PAT}\n")
    _run(repo, "add", "leak.md")
    _run(repo, "commit", "-m", "manual change")
    result = _make_watcher(repo, gitleaks_mode="block").push_pending()
    assert result["status"] == "blocked"
    assert subprocess.run(["git", "-C", str(repo), "rev-list", "--count", "@{u}..HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip() == "1"


def test_resolved_local_commit_failure_clears_health(repo):
    health = HealthTracker()
    w = _make_watcher(repo, health=health, gitleaks_mode="off")
    for _ in range(3):
        health.record_push(ok=False, error="commit failed")
    assert w.push_pending()["status"] == "noop"
    assert health.status["push_failures_consecutive"] == 0


def test_retry_unpushed_commits_after_watcher_restart(repo, tmp_path):
    _run(repo, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    (repo / "pending.md").write_text("pending\n")
    assert _make_watcher(repo, gitleaks_mode="off").push_pending()["status"] == "failed"
    _run(repo, "remote", "set-url", "origin", str(tmp_path / "remote.git"))
    assert _make_watcher(repo, gitleaks_mode="off").push_pending()["status"] == "ok"


def test_push_failure_is_reported_not_swallowed(repo):
    """The core regression: a rejected push must surface as failed."""
    health = HealthTracker()
    w = _make_watcher(repo, health=health, gitleaks_mode="off")
    _run(repo, "remote", "set-url", "origin", "/nonexistent/path/repo.git")
    (repo / "new.md").write_text("content\n")

    result = w.push_pending()

    assert result["status"] == "failed"
    assert result["error"]
    assert health.status["last_push_ok"] is False
    assert health.status["last_push_error"]


@pytest.mark.skipif(not _gitleaks_available(), reason="gitleaks not installed")
def test_gitleaks_blocks_commit_on_secret(repo):
    health = HealthTracker()
    w = _make_watcher(repo, health=health, gitleaks_mode="block")
    (repo / "nested").mkdir()
    (repo / "nested" / "leak.md").write_text(f"export GITHUB_TOKEN={FAKE_PAT}\n")

    result = w.push_pending()

    assert result["status"] == "blocked"
    assert result["findings"]
    # Paths are repo-relative, not scratch-directory paths
    assert any(f["file"] == "nested/leak.md" for f in result["findings"])
    assert health.status["last_push_ok"] is False
    # Nothing was committed
    log = subprocess.run(["git", "-C", str(repo), "log", "--oneline"],
                         capture_output=True, text=True, timeout=10)
    assert log.stdout.strip().count("\n") == 0


@pytest.mark.skipif(not _gitleaks_available(), reason="gitleaks not installed")
def test_gitleaks_warn_mode_pushes_anyway(repo):
    w = _make_watcher(repo, gitleaks_mode="warn")
    (repo / "leak.md").write_text(f"export GITHUB_TOKEN={FAKE_PAT}\n")

    result = w.push_pending()

    assert result["status"] == "ok"
    assert result["scan"] == "warned"
    assert result["findings"]


@pytest.mark.skipif(not _gitleaks_available(), reason="gitleaks not installed")
def test_gitleaks_clean_content_passes(repo):
    w = _make_watcher(repo, gitleaks_mode="block")
    (repo / "clean.md").write_text("# Notes\n\nNothing secret here.\n")

    result = w.push_pending()

    assert result["status"] == "ok"
    assert result["scan"] == "clean"


def test_missing_gitleaks_is_reported_not_silent(repo, monkeypatch):
    """An unavailable scanner must be visible, never a silent pass."""
    w = _make_watcher(repo, gitleaks_mode="block")
    monkeypatch.setattr(
        "flaiwheel.watcher.subprocess.run",
        MagicMock(side_effect=FileNotFoundError("gitleaks")),
    )
    scan = w._scan_staged_for_secrets(repo)
    assert scan["status"] == "unavailable"
    assert scan["error"]
