"""Connection profiles, public metadata and transport authentication.

Local Docker deployments rely on loopback *host publications*, not the peer IP
seen inside the container. Legacy deployments retain their historical behavior.
"""
from __future__ import annotations

import hmac
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit

from starlette.responses import JSONResponse

from .config import Config


def validate_connection(config: Config, tls: dict) -> None:
    for value, name in ((config.external_mcp_url, "MCP_EXTERNAL_MCP_URL"),
                        (config.external_web_url, "MCP_EXTERNAL_WEB_URL")):
        if not value:
            if config.connection_mode == "remote":
                raise ValueError(f"{name} is required for remote mode")
            continue
        url = urlsplit(value)
        if (url.scheme not in ("http", "https") or not url.hostname
                or url.username or url.password or url.query or url.fragment):
            raise ValueError(f"{name} must be an absolute HTTP(S) URL without credentials/query/fragment")
        if config.connection_mode == "remote" and url.scheme != "https":
            raise ValueError(f"{name} must use HTTPS in remote mode")
    if config.connection_mode == "remote":
        if config.transport != "sse" or not tls:
            raise ValueError("Remote mode requires native TLS for both Web and MCP; no HTTP fallback")
        if not config.mcp_auth_required:
            raise ValueError("Remote mode requires MCP_MCP_AUTH_REQUIRED=true")


def token_path(config: Config) -> Path:
    return Path(config.mcp_token_file)


def load_token(config: Config, *, create: bool = False) -> str:
    """Keep the bearer in an owner-only file, never in config/API responses."""
    path = token_path(config)
    if any(parent.is_symlink() for parent in (path, *path.parents)):
        raise ValueError("MCP bearer path must not contain symlinks")
    if create and not path.exists():
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "w") as stream:
                stream.write(secrets.token_urlsafe(32))
    import stat
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd) as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077
                    or info.st_uid != os.geteuid()):
                raise ValueError("MCP bearer file must be an owned regular owner-only file (chmod 600)")
            token = stream.read(4097).strip()
    except OSError as exc:
        raise ValueError("Cannot securely read MCP bearer file") from exc
    if not 32 <= len(token) <= 4096 or not token.isascii() or any(c.isspace() for c in token):
        raise ValueError("MCP bearer must contain 32–4096 ASCII characters and no whitespace")
    return token


def bearer_matches(header: str, token: str) -> bool:
    scheme, _, value = header.partition(" ")
    return scheme.lower() == "bearer" and hmac.compare_digest(value.encode(), token.encode())


class BearerMiddleware:
    """Authenticate every MCP route, including SSE POST messages and reconnects."""
    def __init__(self, app, token: str):
        self.app, self.token = app, token

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers", []))
            if not bearer_matches(headers.get(b"authorization", b"").decode("latin1"), self.token):
                response = JSONResponse({"detail": "Bearer token required"}, status_code=401,
                                        headers={"WWW-Authenticate": "Bearer"})
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def connection_info(config: Config, *, hostname: str = "localhost") -> dict:
    scheme = "https" if config.sse_tls_auto or config.sse_tls_configured else "http"
    host = f"[{hostname}]" if ":" in hostname and not hostname.startswith("[") else hostname
    result = {
        "mode": config.connection_mode,
        "mcp_url": config.external_mcp_url or f"{scheme}://{host}:{config.sse_port}/sse",
        "web_url": config.external_web_url or f"{scheme if config.connection_mode == 'remote' else 'http'}://{host}:{config.web_port}",
        "bearer_required": config.mcp_auth_required,
        "client_ready": False,
        "warning": ("Legacy profile: exposure/authentication unchanged. Review host publications and TLS."
                    if config.connection_mode == "legacy" else
                    "Client trust, bearer configuration and an MCP handshake must be verified on each client."),
        "ca_download": None,
        "ca_fingerprint": None,
    }
    if config.sse_tls_auto and not config.sse_tls_configured:
        ca = config.sse_tls_dir_resolved / "ca.pem"
        if ca.is_file():
            from cryptography import x509
            from .tls import fingerprint
            result["ca_fingerprint"] = fingerprint(x509.load_pem_x509_certificate(ca.read_bytes()))
            result["ca_download"] = "/api/connection/ca.pem"
    return result
