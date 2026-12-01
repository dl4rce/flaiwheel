"""Production image + real GitLab, real embeddings, Web API and MCP SSE."""
import asyncio
import base64
import hashlib
import ipaddress
import json
import os
import secrets
import shutil
import socket
import subprocess
import time
import uuid
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from mcp import ClientSession
from mcp.client.sse import sse_client

from gitlab_sandbox import GitLabSandbox, docker

pytestmark = pytest.mark.skipif(os.environ.get("FLAIWHEEL_GITLAB_E2E") != "1",
                               reason="opt-in production two-container GitLab E2E")


def certificates(root):
    root.mkdir()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Disposable integration CA")])
    now = datetime.now(timezone.utc)
    ca = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
          .public_key(key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=2))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
          .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
              key_encipherment=False, data_encipherment=False, key_agreement=False,
              key_cert_sign=True, crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
          .sign(key, hashes.SHA256()))
    server_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    server = (x509.CertificateBuilder().subject_name(x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "gitlab.test")])).issuer_name(subject)
        .public_key(server_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=2))
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(server_key.public_key()), critical=False)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("gitlab.test"),
            x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .sign(key, hashes.SHA256()))
    for name, cert in (("ca.crt", ca), ("server.crt", server)):
        (root / name).write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (root / "server.key").write_bytes(server_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption()))
    (root / "server.key").chmod(0o600)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ProductionSandbox:
    def __init__(self):
        self.name = "flaiwheel-e2e-" + uuid.uuid4().hex[:12]
        self.root = Path.cwd() / ("." + self.name)
        self.network = self.name + "-net"
        self.volumes = [self.name + "-data", self.name + "-docs"]
        self.gitlab = None
        self.created = []
        self.web_port, self.sse_port = free_port(), free_port()
        self.password = secrets.token_urlsafe(24)
        self.image = os.environ.get("FLAIWHEEL_E2E_IMAGE", "flaiwheel-gitlab-staging:local")

    def start(self):
        self.root.mkdir(mode=0o700)
        certificates(self.root / "tls")
        docker("image", "inspect", self.image)
        docker("network", "create", self.network)
        self.created.append(("network", self.network))
        self.gitlab = GitLabSandbox(tls_dir=self.root / "tls", network=self.network)
        self.gitlab.start()
        for volume in self.volumes:
            docker("volume", "create", volume)
            self.created.append(("volume", volume))
        salt = secrets.token_hex(16)
        digest = hashlib.sha256(f"{salt}:{self.password}".encode()).hexdigest()
        env = os.environ.copy()
        env.update(MCP_AUTH_PASSWORD_HASH=f"{salt}:{digest}", MCP_EMBEDDING_MODEL="all-MiniLM-L6-v2",
                   MCP_RERANKER_ENABLED="false", MCP_GITLEAKS_MODE="block",
                   MCP_GIT_SYNC_INTERVAL="0", MCP_SSE_ALLOWED_HOSTS=f"127.0.0.1:{self.sse_port}",
                   HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1")
        args = ["docker", "run", "--detach", "--name", self.name, "--network", self.network,
                "--memory", "2500m", "--publish", f"127.0.0.1:{self.web_port}:8080",
                "--publish", f"127.0.0.1:{self.sse_port}:8081",
                "--volume", f"{self.volumes[0]}:/data", "--volume", f"{self.volumes[1]}:/docs",
                "--volume", f"{(self.root / 'tls' / 'ca.crt').resolve()}:/usr/local/share/ca-certificates/gitlab-test.crt:ro"]
        for key in env:
            if key.startswith("MCP_") or key in ("HF_HUB_DISABLE_TELEMETRY", "DO_NOT_TRACK"):
                args += ["--env", key]
        # Trust the private CA in the standard OS store; retain production entrypoint.
        args += ["--entrypoint", "bash", self.image, "-c",
                 "update-ca-certificates >/dev/null && exec scripts/entrypoint.sh"]
        result = subprocess.run(args, env=env, capture_output=True, timeout=120)
        assert result.returncode == 0, "Production container failed to start"
        self.created.append(("container", self.name))
        self.client = httpx.Client(base_url=f"http://127.0.0.1:{self.web_port}",
                                   auth=("admin", self.password), timeout=300, trust_env=False)
        self.wait_ready()
        return self

    def wait_ready(self):
        deadline = time.monotonic() + 1200
        while time.monotonic() < deadline:
            try:
                if self.client.get("/health").status_code == 200:
                    print(f"Production Flaiwheel ready at loopback port {self.web_port}", flush=True)
                    return
            except httpx.HTTPError:
                pass
            time.sleep(5)
        raise AssertionError("Production image readiness timed out (embedding download or startup failure)")

    def api(self, method, path, body=None, expected=200):
        result = self.client.request(method, path, json=body)
        assert result.status_code == expected, f"Web API {method} {path}: HTTP {result.status_code}"
        return result.json()

    def search(self, marker, project="e2e"):
        result = self.api("POST", f"/api/search?project={project}", {"query": marker, "top_k": 5})
        assert result["count"] > 0, "Real embedding search returned no documents"
        assert marker in json.dumps(result), "Expected dummy document missing from search results"
        return result

    def close(self):
        if hasattr(self, "client"):
            self.client.close()
        if ("container", self.name) in self.created:
            captured = subprocess.run(["docker", "logs", "--tail", "160", self.name],
                                      capture_output=True, text=True, timeout=30)
            logs = captured.stdout + captured.stderr
            for secret in [self.password, self.gitlab.admin_token, *self.gitlab.tokens]:
                if secret:
                    logs = logs.replace(secret, "<redacted>")
            (Path.cwd() / ".gitlab-e2e-diagnostics.log").write_text(logs)
        for kind, name in reversed(self.created):
            if kind == "container":
                docker("rm", "--force", name)
            elif kind == "volume":
                docker("volume", "rm", name)
        if self.gitlab:
            self.gitlab.close()
        for kind, name in reversed(self.created):
            if kind == "network":
                docker("network", "rm", name)
        if self.root.exists():
            shutil.rmtree(self.root)


@pytest.fixture(scope="module")
def production():
    instance = ProductionSandbox()
    try:
        yield instance.start()
    finally:
        instance.close()


async def mcp_write(instance):
    async with sse_client(f"http://127.0.0.1:{instance.sse_port}/sse", timeout=60,
                          sse_read_timeout=300) as streams:
        async with ClientSession(*streams) as session:
            initialized = await session.initialize()
            assert initialized.serverInfo.name
            tools = await session.list_tools()
            assert {"search_docs", "write_best_practice", "set_project"} <= {t.name for t in tools.tools}
            bound = await session.call_tool("set_project", {"name": "e2e"})
            assert not bound.isError
            write = await session.call_tool("write_best_practice", {
                "title": "Nebulaquartz generated integration rule",
                "context": "Generated dummy documentation used only in the disposable integration environment.",
                "rule": "Nebulaquartz fixtures remain local to the test server and contain no real source code.",
                "rationale": "Keeping generated fixtures separate ensures repeatable repository integration verification.",
                "project": "e2e",
            })
            assert not write.isError
            text = " ".join(c.text for c in write.content if hasattr(c, "text"))
            assert "Auto-push: ok" in text or "Auto-pushed" in text, "MCP write did not confirm Git push"
            search = await session.call_tool("search_docs", {"query": "Nebulaquartz", "project": "e2e"})
            assert not search.isError
            assert "Nebulaquartz" in str(search)
            return text


def test_production_web_mcp_gitlab_sync_restart_rotation(production):
    p = production
    gl = p.gitlab
    group = gl.api("POST", "/groups", {"name": "Dummy E2E", "path": "dummy-e2e"})
    nested = gl.api("POST", "/groups", {"name": "Nested", "path": "nested", "parent_id": group["id"]})
    repo = gl.api("POST", "/projects", {"name": "generated-knowledge", "namespace_id": nested["id"],
        "visibility": "private", "initialize_with_readme": True, "default_branch": "main"})
    marker = "Cobaltmarigold"
    gl.api("POST", f"/projects/{repo['id']}/repository/files/seed.md", {
        "branch": "main", "content": f"# {marker} local integration\n\n"
        "This generated dummy guide describes a private nested repository used for end-to-end testing. "
        "It contains only synthetic documentation, no user code, credentials or customer information. "
        "The production Flaiwheel image must index this text with real local embeddings and return it in search.\n",
        "commit_message": "Add generated dummy integration guide"})
    token = gl.repository_token(group["id"])
    p.group_id = group["id"]
    # GitLab bot membership/token provisioning can be eventually consistent.
    token_deadline = time.monotonic() + 60
    credential = base64.b64encode(("oauth2:" + token).encode()).decode()
    endpoint = gl.base_url + "/dummy-e2e/nested/generated-knowledge.git/info/refs?service=git-upload-pack"
    while True:
        request = urllib.request.Request(
            endpoint, headers={"Authorization": "Basic " + credential})
        try:
            with gl.opener().open(request, timeout=10) as response:
                if response.status == 200:
                    break
        except OSError:
            if time.monotonic() >= token_deadline:
                raise AssertionError("GitLab scoped repository token did not become ready") from None
            time.sleep(2)
    url = repo["http_url_to_repo"]
    assert url.startswith("https://gitlab.test/dummy-e2e/nested/")
    assert p.client.get("/").status_code == 200
    created = p.api("POST", "/api/projects", {"name": "e2e", "git_repo_url": url,
        "git_token": token, "git_provider": "gitlab", "git_sync_interval": 0})
    assert created["status"] == "success"
    indexed = p.api("POST", "/api/reindex?project=e2e")
    assert indexed["chunks_upserted"] > 0
    p.search(marker)
    asyncio.run(mcp_write(p))
    tree = gl.api("GET", f"/projects/{repo['id']}/repository/tree?recursive=true&per_page=100")
    assert any("nebulaquartz" in entry["path"] for entry in tree), "MCP-generated document not pushed to GitLab"
    remote = "Ambercircuit"
    gl.api("POST", f"/projects/{repo['id']}/repository/files/remote.md", {
        "branch": "main", "content": f"# {remote} remote generated edit\n\n"
        "This synthetic document was created via the GitLab API after the initial clone. "
        "The pull endpoint must fetch the new commit and update the real persisted vector index. "
        "No mocked indexer or transport is used in this end-to-end test.\n", "commit_message": "Add dummy remote edit"})
    pulled = p.api("POST", "/api/git/pull?project=e2e")
    assert pulled["changes_detected"] is True
    p.search(remote)
    p.api("POST", "/api/projects/e2e/config", {"git_token": "invalid-dummy-token"})
    gl.api("POST", f"/projects/{repo['id']}/repository/files/rotation.md", {
        "branch": "main", "content": "# Violetcompass rotation\n\n" + "Generated dummy rotation guide. " * 12,
        "commit_message": "Add dummy rotation edit"})
    failed = p.api("POST", "/api/git/pull?project=e2e")
    assert failed["changes_detected"] is False
    replacement = gl.repository_token(group["id"])
    p.api("POST", "/api/projects/e2e/config", {"git_token": replacement})
    assert p.api("POST", "/api/git/pull?project=e2e")["changes_detected"] is True
    p.search("Violetcompass")
    docker("restart", p.name)
    p.wait_ready()
    projects = p.api("GET", "/api/projects")
    assert any(entry["name"] == "e2e" and entry["chunks"] > 0 for entry in projects["projects"])
    p.search(marker)
    p.search(remote)
    # GitHub provider configuration can coexist without contacting external hosts.
    github = p.api("POST", "/api/projects", {"name": "github-config-only", "git_provider": "github",
        "git_repo_url": "", "git_sync_interval": 0})
    assert github["status"] == "success"
    p.search("Nebulaquartz")
    p.group_id = group["id"]
    print("E2E verified: trusted TLS private nested clone; real embeddings/search; MCP initialize/discover/write/push; "
          "GitLab API confirmation; remote pull/reindex; bad credential/rotation; restart persistence; GitHub configuration coexistence", flush=True)


def test_actual_glab_and_installer_private_nested_onboarding(production):
    p = production
    # Standalone selection also provisions the dummy namespace.
    if not hasattr(p, "group_id"):
        group = p.gitlab.api("POST", "/groups", {"name": "Dummy E2E", "path": "dummy-e2e"})
        p.gitlab.api("POST", "/groups", {"name": "Nested", "path": "nested", "parent_id": group["id"]})
    from installer_harness import run_installer
    glab = os.environ.get("FLAIWHEEL_E2E_GLAB", str(Path.cwd() / ".gitlab-e2e-tools/bin/glab"))
    run_installer(p, glab)
