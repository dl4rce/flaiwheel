"""Opt-in regression tests against an isolated real GitLab CE server."""
import base64
import os
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest

from flaiwheel.config import Config
from flaiwheel.health import HealthTracker
from flaiwheel.watcher import GitWatcher
from gitlab_sandbox import GitLabSandbox

pytestmark = pytest.mark.skipif(
    os.environ.get("FLAIWHEEL_GITLAB_INTEGRATION") != "1",
    reason="opt in with FLAIWHEEL_GITLAB_INTEGRATION=1; starts disposable GitLab Docker",
)


@pytest.fixture(scope="module")
def sandbox():
    instance = GitLabSandbox()
    try:
        yield instance.start()
    finally:
        instance.close()


@pytest.fixture(scope="module")
def repositories(sandbox):
    group = sandbox.api("POST", "/groups", {"name": "Dummy integration", "path": "dummy-integration"})
    nested = sandbox.api("POST", "/groups", {
        "name": "Nested docs", "path": "nested-docs", "parent_id": group["id"],
    })
    projects = [sandbox.api("POST", "/projects", {
        "name": name, "namespace_id": nested["id"], "visibility": "private",
        "initialize_with_readme": True, "default_branch": "main",
    }) for name in ("generated-one", "generated-two")]
    token = sandbox.repository_token(group["id"])
    yield {"group_id": group["id"], "projects": projects, "token": token}


@pytest.fixture
def workspace(monkeypatch):
    root = Path.cwd() / (".gitlab-integration-" + uuid.uuid4().hex)
    root.mkdir(mode=0o700)
    home = root / "home"
    home.mkdir()
    # No host Git configuration, credential helper, hooks, proxies or tracing.
    for key in list(os.environ):
        if key.startswith("GIT_") or key.lower().endswith("_proxy") or key.startswith("MCP_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "http")
    try:
        yield root
    finally:
        shutil.rmtree(root)


def watcher(workspace, project, token, name="docs", provider="gitlab", username=""):
    return GitWatcher(Config(
        _env_file=None, docs_path=str(workspace / name),
        vectorstore_path=str(workspace / (name + "-index")),
        git_repo_url=project["http_url_to_repo"], git_branch="main",
        git_provider=provider, git_username=username, git_token=token,
        git_auto_push=True, gitleaks_mode="off",
    ), indexer=MagicMock(), index_lock=threading.Lock(), health=HealthTracker())


def git(path, *args, token=None):
    env = os.environ.copy()
    if token:
        basic = base64.b64encode(("oauth2:" + token).encode()).decode()
        env.update(GIT_CONFIG_COUNT="2", GIT_CONFIG_KEY_0="http.extraHeader",
                   GIT_CONFIG_VALUE_0="Authorization: Basic " + basic,
                   GIT_CONFIG_KEY_1="credential.helper", GIT_CONFIG_VALUE_1="")
    result = subprocess.run(["git", "-C", str(path), *args], env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, "Local dummy repository Git operation failed"
    return result.stdout.strip()


@pytest.mark.parametrize("project_index", [0, 1])
def test_clone_push_pull_nested_private_projects(sandbox, repositories, workspace, project_index):
    project = repositories["projects"][project_index]
    token = repositories["token"]
    w = watcher(workspace, project, token,
                username="dummy-user@example.local" if project_index else "")
    assert w.clone_if_needed() is True
    assert w.clone_if_needed() is False
    docs = Path(w.config.docs_path)
    assert "/dummy-integration/nested-docs/" in w.config.git_repo_url
    assert git(docs, "remote", "get-url", "origin") == project["http_url_to_repo"]
    (docs / "generated.md").write_text("# Generated dummy documentation\n\nLocal integration fixture only.\n")
    result = w.push_pending()
    assert result["status"] == "ok", "Authenticated push failed"
    assert result["divergence"]["status"] == "synced"
    remote = workspace / "independent-clone"
    git(workspace, "clone", project["http_url_to_repo"], str(remote), token=token)
    assert (remote / "generated.md").read_text() == (docs / "generated.md").read_text()
    sandbox.api("POST", f"/projects/{project['id']}/repository/files/remote-generated.md", {
        "branch": "main", "content": "# Dummy remote change\n", "commit_message": "Add generated dummy document",
    })
    assert w.pull_and_check() is True
    assert (docs / "remote-generated.md").read_text() == "# Dummy remote change\n"
    assert w.pull_and_check() is False
    assert w.health.status["last_pull_ok"] is True
    config = (docs / ".git" / "config").read_text()
    assert token not in config
    assert "extraheader" not in config.lower()
    assert "oauth2@" not in config


def test_bad_credentials_fail_clone_push_pull_and_rotation_recovers(sandbox, repositories, workspace):
    project = repositories["projects"][0]
    token = repositories["token"]
    bad = "invalid-disposable-" + uuid.uuid4().hex
    unauthenticated = watcher(workspace, project, bad, name="bad-clone")
    with pytest.raises(subprocess.CalledProcessError):
        unauthenticated.clone_if_needed()
    w = watcher(workspace, project, token)
    assert w.clone_if_needed()
    docs = Path(w.config.docs_path)
    w.config.git_token = bad
    (docs / "rotation.md").write_text("# Dummy rotation fixture\n")
    assert w.push_pending()["status"] == "failed"
    sandbox.api("POST", f"/projects/{project['id']}/repository/files/pull-rotation.md", {
        "branch": "main", "content": "# Dummy pull rotation\n", "commit_message": "Add dummy rotation document",
    })
    assert w.pull_and_check() is False
    assert w.health.status["last_pull_ok"] is False
    assert not (docs / "pull-rotation.md").exists()
    # Fresh scoped token must be used by an existing clone, without changing origin.
    replacement = sandbox.repository_token(repositories["group_id"])
    w.config.git_token = replacement
    # Rebase the dummy local commit onto the remote update before retrying;
    # real Git correctly refuses a divergent push.
    git(docs, "pull", "--rebase", token=replacement)
    assert w.push_pending()["status"] == "ok"
    sandbox.api("POST", f"/projects/{project['id']}/repository/files/recovered.md", {
        "branch": "main", "content": "# Dummy recovered pull\n", "commit_message": "Add dummy recovery document",
    })
    assert w.pull_and_check() is True
    assert (docs / "recovered.md").exists()
    assert git(docs, "remote", "get-url", "origin") == project["http_url_to_repo"]
    assert all(value not in (docs / ".git" / "config").read_text() for value in (token, bad, replacement))


def test_two_watchers_keep_projects_and_credentials_isolated(sandbox, repositories, workspace):
    watchers = []
    for index, project in enumerate(repositories["projects"]):
        # Separate project tokens ensure credentials are not accidentally shared.
        credential = sandbox.api("POST", f"/projects/{project['id']}/access_tokens", {
            "name": "isolated-dummy-project", "scopes": ["read_repository", "write_repository"],
            "access_level": 40, "expires_at": (date.today() + timedelta(days=1)).isoformat(),
        })["token"]
        sandbox.tokens.append(credential)
        w = watcher(workspace, project, credential, name=f"project-{index}")
        assert w.clone_if_needed()
        (Path(w.config.docs_path) / f"isolated-{index}.md").write_text(f"# Dummy project {index}\n")
        assert w.push_pending()["status"] == "ok"
        watchers.append(w)
    tokens = [w.config.git_token for w in watchers]
    for index, w in enumerate(watchers):
        assert not (Path(w.config.docs_path) / f"isolated-{1-index}.md").exists()
        w.config.git_token = tokens[1-index]
        (Path(w.config.docs_path) / "wrong-project.md").write_text("# Dummy forbidden project credential\n")
        assert w.push_pending()["status"] == "failed"
