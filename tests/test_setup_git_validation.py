"""Setup remote checks must warn safely without undoing project creation."""
import asyncio
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from flaiwheel.config import Config
from flaiwheel.git_validation import validate_git_remote
from flaiwheel.server import create_mcp_server


def git(path, *args):
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


def test_real_remote_dry_run_and_missing_remote(tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "user.name", "Test")
    git(repo, "commit", "--allow-empty", "-m", "initial")
    git(repo, "remote", "add", "origin", str(remote))
    assert validate_git_remote(str(repo), "custom") is None
    # The dry-run must not actually create the branch.
    result = subprocess.run(["git", "-C", str(remote), "show-ref", "--verify", "refs/heads/custom"], capture_output=True)
    assert result.returncode != 0
    git(repo, "push", "origin", "HEAD:refs/heads/custom")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "--branch", "custom", str(remote), str(clone)], check=True, capture_output=True)
    assert validate_git_remote(str(clone), "custom") is None
    git(clone, "config", "user.email", "test@example.invalid")
    git(clone, "config", "user.name", "Test")
    git(clone, "checkout", "--orphan", "unrelated")
    git(clone, "commit", "--allow-empty", "-m", "unrelated")
    assert "push dry-run" in validate_git_remote(str(clone), "custom")
    git(clone, "remote", "set-url", "origin", str(tmp_path / "missing"))
    assert "reachability" in validate_git_remote(str(clone), "custom")


def test_validation_is_noninteractive_bounded_and_hides_git_output(monkeypatch):
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0 if len(calls) == 1 else 1)

    monkeypatch.setattr("flaiwheel.git_validation.subprocess.run", run)
    warning = validate_git_remote("/repo", "feature/example")
    assert "push dry-run" in warning
    assert calls[1][0][-2:] == ["origin", "HEAD:refs/heads/feature/example"]
    for _, options in calls:
        assert options["timeout"] > 0
        assert options["stdin"] == subprocess.DEVNULL
        assert options["stderr"] == subprocess.DEVNULL
        assert options["env"]["GIT_TERMINAL_PROMPT"] == "0"


def test_timeout_gives_safe_warning(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("https://user:secret@example.invalid", 10)

    monkeypatch.setattr("flaiwheel.git_validation.subprocess.run", timeout)
    warning = validate_git_remote("/repo", "main")
    assert "could not complete" in warning
    assert "secret" not in warning


def make_server(tmp_path, remote="https://example.invalid/repo", auto_push=True, existing=False):
    cfg = Config(vectorstore_path=str(tmp_path / "data"))
    ctx = SimpleNamespace(
        name="new", indexer=SimpleNamespace(stats={"total_chunks": 0}),
        watcher=SimpleNamespace(_git_env=lambda: {}),
        merged_config=SimpleNamespace(docs_path=str(tmp_path / "repo"), git_repo_url=remote,
                                      git_branch="main", git_auto_push=auto_push),
    )
    registry = MagicMock()
    registry.all.return_value = []
    registry.get.return_value = ctx if existing else None
    registry.setup_new_project.return_value = ctx
    mcp = create_mcp_server(cfg, registry)
    return mcp, registry


def call_setup(mcp, **kwargs):
    return asyncio.run(mcp._tool_manager._tools["setup_project"].run({"name": "new", **kwargs}))


@pytest.mark.parametrize("failure", ["Git push dry-run check failed; auto-push may fail.", RuntimeError("secret")])
def test_setup_retains_project_and_warns(tmp_path, monkeypatch, failure):
    mcp, registry = make_server(tmp_path)
    def validate(*args, **kwargs):
        if isinstance(failure, Exception):
            raise failure
        return failure
    monkeypatch.setattr("flaiwheel.server.validate_git_remote", validate)
    result = call_setup(mcp, git_repo_url="https://example.invalid/repo")
    assert "created and indexed" in result and "Warning:" in result
    assert "Active project set" in result and "secret" not in result
    registry.setup_new_project.assert_called_once()


@pytest.mark.parametrize("remote,auto_push,existing", [("", True, False), ("url", False, False), ("url", True, True)])
def test_setup_skips_validation(tmp_path, monkeypatch, remote, auto_push, existing):
    mcp, registry = make_server(tmp_path, remote, auto_push, existing)
    validate = MagicMock(side_effect=AssertionError("must not validate"))
    monkeypatch.setattr("flaiwheel.server.validate_git_remote", validate)
    result = call_setup(mcp, git_repo_url=remote, git_auto_push=auto_push)
    assert "Warning:" not in result
    validate.assert_not_called()
    if existing:
        registry.setup_new_project.assert_not_called()
