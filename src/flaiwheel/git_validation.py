# Flaiwheel – Self-improving knowledge base for AI coding agents
# Copyright (c) 2026 4rce.com Digital Technologies GmbH.
# Use of this software is governed by the Business Source License 1.1. See LICENSE.

"""Bounded, noninteractive checks of a project's configured Git remote."""
import os
import subprocess
from pathlib import Path


def validate_git_remote(docs_path: str, branch: str, *, git_env: dict[str, str] | None = None) -> str | None:
    """Return a safe warning on failure, without exposing Git output or URLs.

    A successful dry-run is not proof of future write access: a no-op may not
    exercise server authorization or hooks.
    """
    env = git_env.copy() if git_env is not None else os.environ.copy()
    env.update(GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="false", SSH_ASKPASS="false")
    commands = (
        ("remote reachability", ["ls-remote", "--", "origin"]),
        ("push dry-run", ["push", "--dry-run", "--no-verify", "origin", f"HEAD:refs/heads/{branch}"]),
    )
    for label, args in commands:
        try:
            result = subprocess.run(
                ["git", "-C", str(Path(docs_path)), *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return f"Git {label} check could not complete; auto-push may fail."
        if result.returncode:
            return f"Git {label} check failed; auto-push may fail."
    return None
