"""GitHub/GitLab credentials must stay scoped and out of remote URLs."""
import base64
import threading
from unittest.mock import Mock, patch

import pytest

from flaiwheel.config import Config
from flaiwheel.git_auth import git_environment, resolve_provider
from flaiwheel.watcher import GitWatcher


def settings(env):
    return {env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"]
            for i in range(int(env.get("GIT_CONFIG_COUNT", "0")))}


@pytest.mark.parametrize("url,provider,user", [
    ("https://github.com/org/docs.git", "auto", "x-access-token"),
    ("https://gitlab.com/group/subgroup/docs.git", "auto", "oauth2"),
    ("https://git.example.test:8443/group/docs.git", "gitlab", "oauth2"),
    ("https://git.example.test/group/docs.git", "gitlab", "deploy-user"),
])
def test_scoped_http_credentials(monkeypatch, url, provider, user):
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    token = "special:@/ token"
    env = git_environment(url, token, provider, "deploy-user" if user == "deploy-user" else "")
    config = settings(env)
    assert config[f"http.{url}.extraHeader"] == "Authorization: Basic " + base64.b64encode(f"{user}:{token}".encode()).decode()
    assert config["http.followRedirects"] == "false"
    assert token not in str(config)


@pytest.mark.parametrize("url", ["https://github.com.evil.test/repo.git", "https://example.test/github.com/repo", "git@gitlab.com:group/repo.git"])
def test_unknown_hosts_and_ssh_do_not_receive_http_token(url):
    env = git_environment(url, "secret")
    assert not any("Authorization:" in value for value in env.values())


def test_remote_http_token_rejected_but_loopback_allowed():
    with pytest.raises(ValueError, match="HTTPS"):
        git_environment("http://gitlab.example/group/docs.git", "secret", "gitlab")
    assert settings(git_environment("http://127.0.0.1:18981/g/docs.git", "secret", "gitlab"))


def test_existing_git_environment_preserved(monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.abbrev")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "12")
    assert settings(git_environment("https://gitlab.com/g/r.git", "secret"))["core.abbrev"] == "12"


def test_clone_url_contains_no_token_and_origin_remains_clean(tmp_path):
    url = "https://gitlab.com/group/subgroup/docs.git"
    watcher = GitWatcher(Config(docs_path=str(tmp_path / "clone"), git_repo_url=url, git_token="secret"), Mock(), threading.Lock())
    with patch("flaiwheel.watcher.subprocess.run") as run:
        watcher.clone_if_needed()
    clone = run.call_args_list[0]
    assert url in clone.args[0]
    assert "secret" not in str(clone.args)
    assert settings(clone.kwargs["env"])[f"http.{url}.extraHeader"].startswith("Authorization: Basic ")


def test_self_managed_provider_is_explicit():
    assert resolve_provider("https://git.company.test/team/repo.git") == "auto"
    assert resolve_provider("https://git.company.test/team/repo.git", "gitlab") == "gitlab"
