"""Provider-aware, repository-scoped Git credentials without credential URLs."""
from __future__ import annotations

import base64
import os
from typing import Literal
from urllib.parse import urlsplit

GitProvider = Literal["auto", "github", "gitlab"]


def repository_host(url: str) -> str:
    if "://" not in url and "@" in url:
        return url.split("@", 1)[1].split(":", 1)[0].lower()
    return (urlsplit(url).hostname or "").lower()


def repository_origin(url: str) -> tuple[str, str, int | None]:
    parsed = urlsplit(url)
    return parsed.scheme, repository_host(url), parsed.port


def resolve_provider(url: str, provider: GitProvider = "auto") -> GitProvider:
    if provider != "auto":
        return provider
    host = repository_host(url)
    if host == "github.com":
        return "github"
    if host == "gitlab.com":
        return "gitlab"
    return "auto"


def git_environment(url: str, token: str, provider: GitProvider = "auto", username: str = "") -> dict[str, str]:
    env = os.environ.copy()
    env.update(GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="false", SSH_ASKPASS="false")
    parsed = urlsplit(url)
    resolved = resolve_provider(url, provider)
    if not token or resolved == "auto" or parsed.scheme not in ("http", "https"):
        return env
    if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("Token authentication requires HTTPS (except loopback test servers)")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Use git_token rather than embedding credentials in the repository URL")
    user = username or ("oauth2" if resolved == "gitlab" else "x-access-token")
    credential = base64.b64encode(f"{user}:{token}".encode()).decode()
    count = int(env.get("GIT_CONFIG_COUNT", "0"))
    # URL-scoped headers do not authenticate other repositories or redirect targets.
    settings = {
        f"http.{url.rstrip('/')}.extraHeader": f"Authorization: Basic {credential}",
        "http.followRedirects": "false",
        "credential.helper": "",
    }
    for key, value in settings.items():
        env[f"GIT_CONFIG_KEY_{count}"] = key
        env[f"GIT_CONFIG_VALUE_{count}"] = value
        count += 1
    env["GIT_CONFIG_COUNT"] = str(count)
    return env
