"""Exercise the entrypoint clone block with a fake Git subprocess."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("provider,username", [("gitlab", "oauth2"), ("github", "x-access-token")])
def test_entrypoint_uses_shared_scoped_auth(tmp_path, provider, username):
    script = (Path(__file__).parents[1] / "scripts/entrypoint.sh").read_text()
    block = script.split('python - "${CLONE_TARGET}" <<\'PY\'\n', 1)[1].split('\nPY\n', 1)[0]
    fake = tmp_path / "subprocess.py"
    fake.write_text('''import base64, os

def run(command, check, env):
    assert check
    assert command[-2] == os.environ["MCP_GIT_REPO_URL"]
    assert "private-token" not in str(command)
    headers = [env[f"GIT_CONFIG_VALUE_{i}"] for i in range(int(env["GIT_CONFIG_COUNT"]))]
    expected = "Authorization: Basic " + base64.b64encode((os.environ["EXPECTED_USER"] + ":private-token").encode()).decode()
    assert expected in headers
''')
    env = os.environ.copy()
    env.update(MCP_GIT_REPO_URL=f"https://{provider}.com/team/docs.git", MCP_GIT_PROVIDER=provider,
               MCP_GIT_TOKEN="private-token", EXPECTED_USER=username,
               PYTHONPATH=os.pathsep.join((str(tmp_path), str(Path(__file__).parents[1] / "src"))))
    result = subprocess.run([sys.executable, "-c", block, str(tmp_path / "docs")], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
