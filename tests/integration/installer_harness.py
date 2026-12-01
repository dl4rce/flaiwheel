"""Run the unmodified installer under a PTY with actual glab and isolated HOME.

Only transport routing and scratch-directory placement are adapted. Provider
commands are the real glab binary; Docker commands are the real Docker CLI.
"""
import os
import pty
import select
import shutil
import subprocess
import time
from pathlib import Path

from gitlab_sandbox import docker


def run_installer(production, glab_binary):
    p = production
    gl = p.gitlab
    assert Path(glab_binary).is_file(), "Set FLAIWHEEL_E2E_GLAB to an actual glab binary"
    # The installer's discovery selects the first flaiwheel-* service; never let
    # it see an unrelated service in a shared developer environment.
    running = docker("ps", "--format", "{{.Names}}").splitlines()
    assert all(not n.startswith("flaiwheel-") or n in (p.name, gl.name) for n in running)
    root = p.root / "installer"
    home, bindir, source, scratch = [root / n for n in ("home", "bin", "source", "scratch")]
    for directory in (home, bindir, source, scratch):
        directory.mkdir(parents=True)
    (bindir / "glab").symlink_to(Path(glab_binary).resolve())
    # Installer hardcodes /tmp in several calls; redirect all mktemp allocations
    # into the owned fixture tree without changing the script under test.
    (bindir / "mktemp").write_text('''#!/usr/bin/env python3
import os,sys,tempfile
args=sys.argv[1:]
root=os.environ['INSTALLER_SCRATCH']
if '-d' in args:
 print(tempfile.mkdtemp(prefix='installer-',dir=root))
else:
 fd,path=tempfile.mkstemp(prefix='installer-',dir=root);os.close(fd);print(path)
''')
    real_curl = shutil.which("curl")
    (bindir / "curl").write_text(f'''#!/usr/bin/env python3
import os,sys
# Keep the checkout's version; never consult mutable upstream release metadata.
if any('raw.githubusercontent.com' in a for a in sys.argv): sys.exit(22)
os.execv({real_curl!r},[{real_curl!r},*sys.argv[1:]])
''')
    real_docker = shutil.which("docker")
    (bindir / "docker").write_text(f'''#!/usr/bin/env python3
import os,sys,subprocess
args=sys.argv[1:]
# Discovery must not mistake the disposable GitLab for a Flaiwheel service.
if args[:1]==['ps'] and '{{{{.Names}}}}' in args:
 r=subprocess.run([{real_docker!r},*args],capture_output=True,text=True)
 print('\\n'.join(n for n in r.stdout.splitlines() if n!={gl.name!r}))
 sys.exit(r.returncode)
os.execv({real_docker!r},[{real_docker!r},*args])
''')
    real_git = shutil.which("git")
    (bindir / "git").write_text(f'''#!/usr/bin/env python3
import os,sys
args=sys.argv[1:]
# Preserve canonical origin for installer detection; route real Git transport
# through the published TLS port using the standard insteadOf configuration.
if args==['remote','get-url','origin']:
 args=['config','--get','remote.origin.url']
for key,value in list(os.environ.items()):
 if key.startswith('GIT_CONFIG_KEY_'):
  os.environ[key]=value.replace('https://gitlab.test/',{(gl.base_url+'/')!r})
os.execv({real_git!r},[{real_git!r},*args])
''')
    # macOS lacks flock; provide real advisory locking for installer log lines.
    (bindir / "flock").write_text('''#!/usr/bin/env python3
import fcntl,subprocess,sys
with open(sys.argv[1],'a') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX)
 sys.exit(subprocess.run(sys.argv[2:]).returncode)
''')
    for executable in ("mktemp", "curl", "docker", "git", "flock"):
        (bindir / executable).chmod(0o700)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GIT_", "MCP_", "GLAB_", "GITLAB_")) and not k.lower().endswith("_proxy")}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"),
               GLAB_CONFIG_DIR=str(home / ".config" / "glab-cli"),
               PATH=str(bindir) + os.pathsep + os.environ["PATH"],
               GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", CI="true",
               INSTALLER_SCRATCH=str(scratch), TMPDIR=str(scratch),
               FLAIWHEEL_GIT_PROVIDER="gitlab", FLAIWHEEL_WEB_PORT=str(p.web_port),
               FLAIWHEEL_SSE_PORT=str(p.sse_port), FLAIWHEEL_WEB_BIND="127.0.0.1",
               FLAIWHEEL_SSE_BIND="127.0.0.1", SSL_CERT_FILE=str(p.root / "tls" / "ca.crt"),
               CURL_CA_BUNDLE=str(p.root / "tls" / "ca.crt"),
               GIT_SSL_CAINFO=str(p.root / "tls" / "ca.crt"))
    # glab talks to the real loopback TLS publication, while Git uses a
    # credential-free URL rewrite; Flaiwheel resolves gitlab.test on Docker DNS.
    config = home / ".config" / "glab-cli"
    config.mkdir(parents=True)
    (config / "config.yml").write_text(
        'hosts:\n  gitlab.test:\n    token: ' + gl.admin_token + '\n'
        '    api_protocol: https\n    api_host: ' + gl.base_url.removeprefix("https://") + '\n'
        '    git_protocol: https\n    user: root\n')
    (config / "config.yml").chmod(0o600)
    def command(*args):
        result = subprocess.run(args, cwd=source, env=env, capture_output=True, timeout=120)
        assert result.returncode == 0, f"Installer prerequisite {args[0]} failed"
        return result.stdout.decode()
    command("git", "config", "--global", "user.name", "Dummy installer")
    command("git", "config", "--global", "user.email", "dummy@example.invalid")
    command("git", "config", "--global", f"url.{gl.base_url}/.insteadOf", "https://gitlab.test/")
    command("git", "init", "-b", "main")
    remote = "https://gitlab.test/dummy-e2e/nested/installer-dummy.git"
    command("git", "remote", "add", "origin", remote)
    command("glab", "auth", "status", "--hostname", "gitlab.test")
    # Make the preconfigured disposable password available through the exact
    # normal installer credential discovery path, without printing it.
    docker("exec", "-i", p.name, "python", "-c",
           "import sys;from pathlib import Path;Path('/data/.admin_password').write_text(sys.stdin.read())",
           stdin=p.password)
    script = Path.cwd() / "scripts" / "install.sh"
    bash = shutil.which("bash")
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(source)
        os.execve(bash, [bash, str(script)], env)
    transcript = bytearray()
    deadline = time.monotonic() + 900
    answered = False
    try:
        exit_code = None
        while time.monotonic() < deadline:
            readable, _, _ = select.select([fd], [], [], 1)
            if readable:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    break
                if not data:
                    break
                transcript.extend(data)
                if b"cold-start" in data.lower() or b"bootstrap" in data.lower():
                    if not answered:
                        os.write(fd, b"n\n")
                        answered = True
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                exit_code = os.waitstatus_to_exitcode(status)
                break
        else:
            os.kill(pid, 2)
            raise AssertionError("Actual installer timed out")
    finally:
        os.close(fd)
    if exit_code is None:
        _, status = os.waitpid(pid, 0)
        exit_code = os.waitstatus_to_exitcode(status)
    text = transcript.decode(errors="replace")
    for secret in [p.password, gl.admin_token, *gl.tokens]:
        text = text.replace(secret, "<redacted>")
    # No credential-bearing transcript is persisted.
    assert exit_code == 0, text[-2500:]
    assert "Knowledge repo created and initialized" in text, text[-2500:]
    project = gl.api("GET", "/projects/dummy-e2e%2Fnested%2Finstaller-dummy-knowledge")
    assert project["visibility"] == "private"
    assert project["default_branch"] == "main"
    tree = gl.api("GET", f"/projects/{project['id']}/repository/tree")
    assert any(entry["path"] == "README.md" for entry in tree)
    projects = p.api("GET", "/api/projects")
    assert any(entry["name"] == "installer-dummy" for entry in projects["projects"]), text[-2500:]
    assert (source / ".cursor" / "mcp.json").exists()
    assert (source / ".vscode" / "mcp.json").exists()
    print("Actual glab + unmodified installer PTY verified: private nested repo create, initial main push, "
          "live production registration and generated IDE configs", flush=True)
