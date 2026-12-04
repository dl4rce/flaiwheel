"""Disposable production Web/MCP service, with real downloaded local embeddings.

Opt in with FLAIWHEEL_LOCAL_E2E=1 and FLAIWHEEL_E2E_IMAGE=<built image>.
No build, existing-container discovery, exec, Git provider or model stub is used.
Only generated TLS credentials are bind-mounted; documents are created via MCP.
Use ``with LocalService(connection_mode="remote") as service`` for TLS/bearer.
``api``, ``create_project``, ``search``, ``mcp_session`` and ``recreate`` are the
extension points for lifecycle, sharing and facts integration scenarios.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import time
import uuid

import httpx
from mcp import ClientSession
from mcp.client.sse import sse_client


class LocalService:
    """Own exactly one container and two uniquely named persistent volumes."""

    def __init__(self, *, image: str | None = None, connection_mode: str = "local",
                 readiness_timeout: float = 1200):
        if connection_mode not in {"legacy", "local", "remote"}:
            raise ValueError("Unsupported connection mode")
        self.image = image or os.environ.get("FLAIWHEEL_E2E_IMAGE", "")
        self.connection_mode = connection_mode
        self.readiness_timeout = readiness_timeout
        self.name = "flaiwheel-local-e2e-" + uuid.uuid4().hex
        self.root = Path.cwd() / ("." + self.name)
        self.volumes = [self.name + "-data", self.name + "-docs"]
        self._created_volumes: list[str] = []
        self._container_created = False
        self._root_created = False
        self.client: httpx.Client | None = None
        self.web_url = ""
        self.mcp_url = ""
        self.password = secrets.token_urlsafe(32)
        self.token = secrets.token_urlsafe(48)
        salt = secrets.token_hex(16)
        digest = hashlib.sha256(f"{salt}:{self.password}".encode()).hexdigest()
        self._password_hash = f"{salt}:{digest}"
        self._tls_private_key = ""
        self.diagnostics = ""
        self.verify: ssl.SSLContext | bool = True

    def _redact(self, text: str) -> str:
        basic = base64.b64encode(f"admin:{self.password}".encode()).decode()
        for secret in (self.password, self.token, self._password_hash, basic,
                       self._tls_private_key):
            if secret:
                text = text.replace(secret, "<redacted>")
        text = re.sub(r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----",
                      "<redacted private key>", text, flags=re.DOTALL)
        return re.sub(r"(?im)(authorization\s*[:=]\s*|password\s*[:=]\s*|bearer\s+)\S+",
                      r"\1<redacted>", text)

    def _docker(self, *args: str, env: dict[str, str] | None = None,
                timeout: float = 120) -> str:
        try:
            result = subprocess.run(["docker", *args], env=env, capture_output=True,
                                    text=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise RuntimeError("Owned E2E Docker operation unavailable or timed out") from None
        if result.returncode:
            raise RuntimeError("Owned E2E Docker operation failed: " +
                               self._redact(result.stderr[-3000:])) from None
        output = result.stdout + result.stderr if args and args[0] == "logs" else result.stdout
        return output.strip()

    def _make_tls(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID

        now = datetime.now(timezone.utc)
        ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Disposable local E2E CA")])
        ca = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
              .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
              .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=2))
              .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
              .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
              .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                  key_encipherment=False, data_encipherment=False, key_agreement=False,
                  key_cert_sign=True, crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
              .sign(ca_key, hashes.SHA256()))
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cert = (x509.CertificateBuilder().subject_name(x509.Name([
                    x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")]))
                .issuer_name(subject).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=2))
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.SubjectAlternativeName([
                    x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
                .sign(ca_key, hashes.SHA256()))
        for filename, certificate in (("ca.pem", ca), ("server.pem", cert)):
            (self.root / filename).write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
        self._tls_private_key = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()).decode()
        (self.root / "server.key").write_text(self._tls_private_key)
        (self.root / "server.key").chmod(0o600)
        (self.root / "mcp-token").write_text(self.token)
        (self.root / "mcp-token").chmod(0o600)
        self.verify = ssl.create_default_context(cafile=str(self.root / "ca.pem"))

    def start(self) -> LocalService:
        if os.environ.get("FLAIWHEEL_LOCAL_E2E") != "1":
            raise RuntimeError("Production harness requires FLAIWHEEL_LOCAL_E2E=1")
        if not self.image:
            raise RuntimeError("Set FLAIWHEEL_E2E_IMAGE to an explicitly built production image")
        try:
            self._docker("image", "inspect", self.image)
            self.root.mkdir(mode=0o700)
            self._root_created = True
            if self.connection_mode == "remote":
                self._make_tls()
            for volume in self.volumes:
                self._created_volumes.append(volume)
                self._docker("volume", "create", "--label", f"flaiwheel.e2e.owner={self.name}", volume)
            self._create_container()
            self.wait_ready()
            return self
        except BaseException:
            self.close()
            raise

    def _create_container(self):
        # Local mode lets Docker allocate ports atomically. Remote mode needs
        # advertised URLs before startup; hold both reservations simultaneously,
        # release just before Docker binds, and fail closed on any contention.
        advertised_ports = None
        if self.connection_mode == "remote":
            with socket.socket() as web, socket.socket() as mcp:
                web.bind(("127.0.0.1", 0))
                mcp.bind(("127.0.0.1", 0))
                advertised_ports = (web.getsockname()[1], mcp.getsockname()[1])
        publications = ([f"127.0.0.1:{port}:{internal}" for port, internal in
                         zip(advertised_ports, (8080, 8081))] if advertised_ports else
                        ["127.0.0.1::8080", "127.0.0.1::8081"])
        env_values = {
            "MCP_AUTH_USERNAME": "admin", "MCP_AUTH_PASSWORD_HASH": self._password_hash,
            "MCP_CONNECTION_MODE": self.connection_mode,
            "MCP_EMBEDDING_PROVIDER": "local", "MCP_EMBEDDING_MODEL": "all-MiniLM-L6-v2",
            "MCP_RERANKER_ENABLED": "false", "MCP_GIT_SYNC_INTERVAL": "0",
            "MCP_GIT_AUTO_PUSH": "false", "MCP_GIT_REPO_URL": "", "MCP_GIT_TOKEN": "",
            "MCP_DOCS_PATH": "/docs", "MCP_VECTORSTORE_PATH": "/data/vectorstore",
            "MCP_TRANSPORT": "sse", "MCP_SSE_HOST": "0.0.0.0",
            "MCP_SSE_ALLOWED_HOSTS": "127.0.0.1:*", "MCP_GITLEAKS_MODE": "block",
            "HF_HUB_DISABLE_TELEMETRY": "1", "DO_NOT_TRACK": "1",
        }
        args = ["create", "--name", self.name, "--label", f"flaiwheel.e2e.owner={self.name}",
                "--memory", "2500m", "--publish", publications[0],
                "--publish", publications[1], "--volume", f"{self.volumes[0]}:/data",
                "--volume", f"{self.volumes[1]}:/docs"]
        model_cache = os.environ.get("FLAIWHEEL_E2E_MODEL_CACHE")
        if model_cache:
            cache = Path(model_cache).resolve()
            revision = (cache / "refs" / "main").read_text(encoding="utf-8").strip()
            snapshot = cache / "snapshots" / revision
            if not revision or not snapshot.is_dir():
                raise AssertionError("FLAIWHEEL_E2E_MODEL_CACHE is not a complete Hugging Face model cache")
            args += [
                "--mount", f"type=bind,source={cache},target=/data/models/huggingface/hub/{cache.name},readonly",
                "--mount", f"type=bind,source={cache},target=/data/models/huggingface/hub/models--all-MiniLM-L6-v2,readonly",
                "--mount", f"type=bind,source={snapshot},target=/data/models/sentence-transformers_all-MiniLM-L6-v2,readonly",
            ]
            env_values.update({
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
            })
        if self.connection_mode == "remote":
            env_values.update({
                "MCP_EXTERNAL_WEB_URL": f"https://127.0.0.1:{advertised_ports[0]}",
                "MCP_EXTERNAL_MCP_URL": f"https://127.0.0.1:{advertised_ports[1]}/sse",
                "MCP_MCP_AUTH_REQUIRED": "true", "MCP_MCP_TOKEN_FILE": "/e2e/mcp-token",
                "MCP_SSE_TLS_CERTFILE": "/e2e/server.pem",
                "MCP_SSE_TLS_KEYFILE": "/e2e/server.key",
            })
            args += ["--mount", f"type=bind,source={self.root},target=/e2e,readonly"]
        else:
            env_values["MCP_MCP_AUTH_REQUIRED"] = "false"
        for key in env_values:
            args += ["--env", key]
        # Never pass credentials as process arguments or inherit host MCP config.
        environment = {k: v for k, v in os.environ.items() if not k.startswith("MCP_")}
        environment.update(env_values)
        self._container_created = True
        self._docker(*args, self.image, env=environment)
        self._docker("start", self.name)
        ports = json.loads(self._docker("inspect", "--format", "{{json .NetworkSettings.Ports}}", self.name))
        mapped = []
        for internal in ("8080/tcp", "8081/tcp"):
            bindings = ports[internal]
            if len(bindings) != 1 or bindings[0]["HostIp"] != "127.0.0.1":
                raise AssertionError("Owned E2E service must publish exclusively on loopback")
            mapped.append(int(bindings[0]["HostPort"]))
        if mapped[0] == mapped[1]:
            raise AssertionError("Owned E2E service ports must be unique")
        scheme = "https" if self.connection_mode == "remote" else "http"
        self.web_url = f"{scheme}://127.0.0.1:{mapped[0]}"
        self.mcp_url = f"{scheme}://127.0.0.1:{mapped[1]}/sse"
        self.client = httpx.Client(base_url=self.web_url, auth=("admin", self.password),
                                   verify=self.verify, trust_env=False, timeout=300)

    def wait_ready(self):
        deadline = time.monotonic() + self.readiness_timeout
        while time.monotonic() < deadline:
            try:
                response = self.client.get("/health", timeout=10)
                if response.status_code == 200 and response.json().get("status") in {"ok", "degraded"}:
                    return
            except httpx.ConnectError as error:
                if "CERTIFICATE_VERIFY_FAILED" in str(error):
                    raise AssertionError("Owned E2E TLS certificate validation failed: " +
                                         self._redact(str(error))) from None
            except (httpx.HTTPError, ValueError):
                pass
            state = json.loads(self._docker("inspect", "--format", "{{json .State}}", self.name))
            if not state["Running"]:
                raise AssertionError("Owned production container exited before readiness")
            time.sleep(2)
        raise AssertionError("Owned production service readiness timed out (real model download/startup)")

    def api(self, method: str, path: str, body=None, *, expected: int = 200, params=None):
        response = self.client.request(method, path, json=body, params=params)
        if response.status_code != expected:
            raise AssertionError(f"Web API {method}: HTTP {response.status_code}; " +
                                 self._redact(response.text[:1500]))
        return response.json()

    def create_project(self, name: str, **options):
        return self.api("POST", "/api/projects", {
            "name": name, "display_name": f"Synthetic E2E {name}",
            "git_auto_push": False, "git_sync_interval": 0, **options})

    def search(self, marker: str, *, project: str):
        result = self.api("POST", "/api/search", {"query": marker, "top_k": 5},
                          params={"project": project})
        if not result["count"] or marker not in json.dumps(result):
            raise AssertionError("Real embedding search did not return synthetic marker")
        return result

    @asynccontextmanager
    async def mcp_session(self, *, project: str | None = None):
        """Real SDK SSE session; callers may issue any forthcoming feature tool."""
        def client_factory(headers=None, timeout=None, auth=None):
            return httpx.AsyncClient(headers=headers, timeout=timeout, auth=auth,
                                     verify=self.verify, trust_env=False, follow_redirects=True)

        headers = {"Authorization": f"Bearer {self.token}"} if self.connection_mode == "remote" else None
        async with sse_client(self.mcp_url, headers=headers, timeout=60, sse_read_timeout=300,
                              httpx_client_factory=client_factory) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                if project:
                    await self.call_tool(session, "set_project", {"name": project})
                yield session

    async def call_tool(self, session, name: str, arguments: dict | None = None) -> str:
        result = await session.call_tool(name, arguments or {})
        text = "\n".join(item.text for item in result.content if hasattr(item, "text"))
        if result.isError:
            raise AssertionError(f"MCP tool {name} failed: " + self._redact(text[:1500]))
        return text

    def recreate(self):
        """Replace the process/container, retaining only this test's named volumes."""
        self.client.close()
        self.client = None
        self._docker("rm", "--force", self.name)
        self._container_created = False
        self._create_container()
        self.wait_ready()

    def close(self):
        errors = []
        if self.client is not None:
            self.client.close()
            self.client = None
        if self._container_created:
            try:
                self.diagnostics = self._redact(self._docker("logs", "--tail", "120", self.name))
            except RuntimeError:
                self.diagnostics = "Owned container diagnostics unavailable"
            try:
                self._docker("rm", "--force", self.name)
                self._container_created = False
            except RuntimeError as error:
                errors.append(str(error))
        for volume in list(reversed(self._created_volumes)):
            try:
                self._docker("volume", "rm", volume)
                self._created_volumes.remove(volume)
            except RuntimeError as error:
                errors.append(str(error))
        if self._root_created:
            try:
                shutil.rmtree(self.root)
                self._root_created = False
            except OSError:
                errors.append("Owned E2E scratch cleanup failed")
        if errors:
            raise RuntimeError("; ".join(errors))

    def __enter__(self):
        return self.start()

    def __exit__(self, *_):
        self.close()
