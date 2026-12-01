"""Behavioral profile, authentication and installer regression tests."""
import asyncio
import json
import os
import subprocess
import threading
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from flaiwheel.config import Config
from flaiwheel.connection import BearerMiddleware, connection_info, load_token, validate_connection
from flaiwheel.web import create_web_app


def remote(**kwargs):
    return Config(connection_mode="remote", external_mcp_url="https://remote.test:18081/sse",
                  external_web_url="https://remote.test:18080", mcp_auth_required=True, **kwargs)


def test_remote_fails_closed():
    cfg = remote()
    with pytest.raises(ValueError, match="native TLS"):
        validate_connection(cfg, {})
    validate_connection(cfg, {"ssl_certfile": "cert", "ssl_keyfile": "key"})
    cfg.mcp_auth_required = False
    with pytest.raises(ValueError, match="AUTH_REQUIRED"):
        validate_connection(cfg, {"ssl_certfile": "cert"})
    cfg.external_web_url = "http://remote.test"
    with pytest.raises(ValueError, match="HTTPS"):
        validate_connection(cfg, {"ssl_certfile": "cert"})


def test_secret_persists_privately_and_rejects_symlink(tmp_path):
    cfg = Config(mcp_token_file=str(tmp_path / "secrets/token"))
    token = load_token(cfg, create=True)
    assert load_token(cfg, create=True) == token
    assert (Path(cfg.mcp_token_file).stat().st_mode & 0o777) == 0o600
    assert token not in json.dumps(cfg.to_safe_dict())
    link = tmp_path / "link"
    link.symlink_to(cfg.mcp_token_file)
    cfg.mcp_token_file = str(link)
    with pytest.raises(ValueError, match="symlink"):
        load_token(cfg, create=True)
    cfg.mcp_token_file = str(tmp_path / "secrets/token")
    Path(cfg.mcp_token_file).chmod(0o644)
    with pytest.raises(ValueError, match="owner-only"):
        load_token(cfg)


def test_mcp_auth_guards_sse_post_and_reconnect():
    async def endpoint(request):
        return JSONResponse({"ok": True})
    app = BearerMiddleware(Starlette(routes=[Route("/sse", endpoint),
                            Route("/messages/", endpoint, methods=["POST"])]), "x" * 43)
    with TestClient(app) as client:
        for path, method in (("/sse", "GET"), ("/messages/?session_id=123", "POST")):
            assert client.request(method, path).status_code == 401
            assert client.request(method, path, headers={"Authorization": "Bearer wrong"}).status_code == 401
            assert client.request(method, path, headers={"Authorization": "Bearer " + "x" * 43}).status_code == 200


@pytest.mark.parametrize("peer", ["127.0.0.1", "::1", "172.17.0.1"])
def test_remote_web_no_loopback_or_proxy_bypass(tmp_path, peer):
    cfg = remote(mcp_token_file=str(tmp_path / "token"))
    token = load_token(cfg, create=True)
    auth = Mock()
    auth.verify.side_effect = lambda user, password: user == "admin" and password == "password"
    app = create_web_app(cfg, Mock(), threading.Lock(), auth)
    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(peer, 1)), base_url="https://remote.test") as client:
            assert (await client.get("/", headers={"X-Forwarded-For": "127.0.0.1"})).status_code == 401
            assert (await client.get("/api/connection/ca.pem")).status_code == 401
            result = await client.get("/api/connection", auth=("admin", "password"))
            assert result.status_code == 200
            assert result.json()["mcp_url"] == cfg.external_mcp_url
            assert result.json()["client_ready"] is False
            assert token not in result.text
            assert (await client.get("/api/connection", headers={"Authorization": "Bearer " + token})).status_code == 200
    asyncio.run(check())


@pytest.mark.parametrize("mode,peer,expected", [("legacy", "127.0.0.1", 200), ("legacy", "172.17.0.1", 401), ("local", "172.17.0.1", 200)])
def test_local_docker_and_legacy_hook_compatibility(mode, peer, expected):
    app = create_web_app(Config(connection_mode=mode), Mock(), threading.Lock(), Mock())
    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(peer, 1)), base_url="http://localhost") as client:
            assert (await client.get("/")).status_code == expected
    asyncio.run(check())


def test_only_public_ca_downloaded(tmp_path):
    from flaiwheel.tls import ensure_automatic_tls
    material = ensure_automatic_tls(tmp_path / "tls", hosts=["remote.test"], bind_host="0.0.0.0")
    cfg = Config(connection_mode="local", sse_tls_auto=True, sse_tls_dir=str(tmp_path / "tls"))
    info = connection_info(cfg)
    assert info["ca_fingerprint"] == material.ca_fingerprint
    with TestClient(create_web_app(cfg, Mock(), threading.Lock(), Mock())) as client:
        response = client.get(info["ca_download"])
        assert response.content == material.ca_cert.read_bytes()
        assert b"PRIVATE KEY" not in response.content
        assert client.get("/api/connection/server.key").status_code == 404


def test_deployment_env_overrides_stale_saved_profile(tmp_path, monkeypatch):
    import flaiwheel.config as module
    saved = tmp_path / "config.json"
    saved.write_text(json.dumps({"connection_mode": "legacy", "sse_tls_auto": False}))
    monkeypatch.setattr(module, "CONFIG_FILE", saved)
    monkeypatch.setenv("MCP_CONNECTION_MODE", "remote")
    monkeypatch.setenv("MCP_SSE_TLS_AUTO", "true")
    cfg = Config.load()
    assert cfg.connection_mode == "remote" and cfg.sse_tls_auto


INSTALLER = Path(__file__).resolve().parents[1] / "scripts/install.sh"


def run_profile(env, answers=""):
    source = INSTALLER.read_text()
    block = source[source.index('CONNECTION_MODE="legacy"'):source.index('# ══════════════════════════════════════════════════════\n#  Host-side URL')]
    # Exercise exact production selection without Docker or host side effects.
    block = block.replace('</dev/tty', '')
    prelude = '''set -e
warn() { :; }
die() { echo "$*" >&2; exit 1; }
WEB_PORT=18080; SSE_PORT=18081; WEB_BIND=127.0.0.1; SSE_BIND=127.0.0.1
TLS_AUTO=0; TLS_AUTO_EXPLICIT=false
'''
    result = subprocess.run(["bash", "-c", prelude + block + '\nprintf "%s\\n" "$CONNECTION_MODE" "$WEB_BIND" "$EXTERNAL_MCP_URL" "${CONNECTION_ENV[@]}"'],
                            input=answers, text=True, capture_output=True,
                            env={**os.environ, **env})
    return result


def test_enter_installs_local_loopback_http():
    result = run_profile({}, "\n")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:3] == ["local", "127.0.0.1", "http://127.0.0.1:18081/sse"]


def test_remote_is_explicit_tls_and_auth():
    result = run_profile({"FLAIWHEEL_CONNECTION_MODE": "remote", "FLAIWHEEL_REMOTE_HOST": "remote.test", "FLAIWHEEL_REMOTE_TLS": "private-ca"})
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:3] == ["remote", "0.0.0.0", "https://remote.test:18081/sse"]
    assert "MCP_MCP_AUTH_REQUIRED=true" in result.stdout


def test_installer_remote_rejects_invalid_host():
    result = run_profile({"FLAIWHEEL_CONNECTION_MODE": "remote", "FLAIWHEEL_REMOTE_HOST": "http://bad/", "FLAIWHEEL_REMOTE_TLS": "private-ca"})
    assert result.returncode != 0


def test_installer_remote_external_certificate_requires_pair(tmp_path):
    result = run_profile({"FLAIWHEEL_CONNECTION_MODE": "remote", "FLAIWHEEL_REMOTE_HOST": "remote.test",
                          "FLAIWHEEL_REMOTE_TLS": "certificate", "FLAIWHEEL_TLS_SOURCE": str(tmp_path)})
    assert result.returncode != 0
    (tmp_path / "server.crt").write_text("certificate")
    (tmp_path / "server.key").write_text("key")
    result = run_profile({"FLAIWHEEL_CONNECTION_MODE": "remote", "FLAIWHEEL_REMOTE_HOST": "remote.test",
                          "FLAIWHEEL_REMOTE_TLS": "certificate", "FLAIWHEEL_TLS_SOURCE": str(tmp_path)})
    assert result.returncode == 0, result.stderr
    assert "MCP_SSE_TLS_CERTFILE=/run/flaiwheel-tls/server.crt" in result.stdout


@pytest.mark.parametrize("mode", ["legacy", "local", "remote"])
def test_updates_preserve_existing_profiles_and_remote_refuses_downgrade(mode):
    source = INSTALLER.read_text()
    block = source[source.index('CONNECTION_MODE="legacy"'):source.index('# ══════════════════════════════════════════════════════\n#  Host-side URL')]
    prelude = '''set -e
warn() { :; }
die() { echo "$*" >&2; exit 1; }
docker() {
 case "$*" in
   *Config.Env*) printf '%s\\n' 'MCP_CONNECTION_MODE=PROFILE_VALUE' 'MCP_EXTERNAL_MCP_URL=https://kept.test:18081/sse' 'MCP_EXTERNAL_WEB_URL=https://kept.test:18080' ;;
 esac
}
EXISTING_CONTAINER=owned-test
TLS_AUTO_EXPLICIT=SWITCH_VALUE; TLS_AUTO=0
'''.replace("PROFILE_VALUE", mode)
    for explicit in ("true", "false"):
        result = subprocess.run(["bash", "-c", prelude.replace("SWITCH_VALUE", explicit) + block + '\nprintf "%s" "$CONNECTION_MODE|$EXTERNAL_MCP_URL"'], text=True, capture_output=True)
        if mode == "remote" and explicit == "true":
            assert result.returncode != 0 and "downgrade" in result.stderr
        else:
            assert result.returncode == 0, result.stderr
            assert result.stdout == mode + "|https://kept.test:18081/sse"


def test_secret_rejects_non_ascii_and_directory_symlink(tmp_path):
    directory = tmp_path / "real"
    directory.mkdir()
    token = directory / "token"
    token.write_text("é" * 40)
    token.chmod(0o600)
    with pytest.raises(ValueError, match="ASCII"):
        load_token(Config(mcp_token_file=str(token)))
    (tmp_path / "alias").symlink_to(directory, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        load_token(Config(mcp_token_file=str(tmp_path / "alias/token")))


def test_hook_verified_https_bearer_and_no_plaintext_fallback(tmp_path):
    import http.server
    import ssl
    from flaiwheel.tls import ensure_automatic_tls

    material = ensure_automatic_tls(tmp_path / "tls", hosts=["localhost"], bind_host="127.0.0.1")
    token = "test-bearer-" + "x" * 32
    token_file = tmp_path / "token"
    token_file.write_text(token)
    token_file.chmod(0o600)
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b"ok")
            self.wfile.flush()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(material.server_cert), str(material.server_key))
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    source = (INSTALLER.parent / "flaiwheel-hook.sh").read_text()
    function = source[source.index('_hook_curl() {'):source.index('# ── Check Flaiwheel is reachable')]
    url = f"https://127.0.0.1:{server.server_port}/health"
    env = {**os.environ, "FLAIWHEEL_TOKEN_FILE": str(token_file), "FLAIWHEEL_CA_FILE": str(material.ca_cert)}
    try:
        command = ['bash', '-c', 'set -o pipefail\n' + function + '\n_hook_curl "$1" --max-time 3', 'hook', url]
        result = subprocess.run(command, env=env, text=True, capture_output=True)
        assert result.returncode == 0 and result.stdout == "ok"
        assert seen == ["Bearer " + token]
        # No CA trust and no secure secret must fail before any authenticated request.
        for overrides in ({"FLAIWHEEL_CA_FILE": ""}, {"FLAIWHEEL_TOKEN_FILE": str(tmp_path / "missing")}):
            result = subprocess.run(command, env={**env, **overrides}, text=True, capture_output=True)
            assert result.returncode != 0
            assert token not in result.stdout + result.stderr
        assert seen == ["Bearer " + token]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_client_specific_secret_references_and_no_cli_shell_expansion():
    source = INSTALLER.read_text()
    helpers = source[source.index('_client_entry_json() {'):source.index('# Copy the CA out of the container')]
    result = subprocess.run(['bash', '-c', 'CONNECTION_MODE=remote; CLIENT_SSE_URL=https://remote.test/sse\n' + helpers + '\n_client_entry_json claude; echo; _client_entry_json'], text=True, capture_output=True)
    claude, cursor = map(json.loads, result.stdout.splitlines())
    assert claude['headers']['Authorization'] == 'Bearer ${FLAIWHEEL_MCP_TOKEN}'
    assert cursor['headers']['Authorization'] == 'Bearer ${env:FLAIWHEEL_MCP_TOKEN}'
    template = (INSTALLER.parent.parent / 'src/flaiwheel/templates/index.html').read_text()
    assert " --header \\'Authorization: Bearer ${FLAIWHEEL_MCP_TOKEN}\\'" in template


def test_remote_webhook_requires_auth_and_health_has_no_project_data(tmp_path):
    cfg = remote(mcp_token_file=str(tmp_path / "token"))
    load_token(cfg, create=True)
    registry = Mock()
    registry.all.return_value = []
    registry.get_default.return_value = None
    auth = Mock()
    auth.verify.side_effect = lambda user, password: user == "admin" and password == "password"
    with TestClient(create_web_app(cfg, registry, threading.Lock(), auth)) as client:
        assert client.post('/webhook/github', json={}).status_code == 401
        # Once authenticated, legacy HMAC/project matching still applies.
        assert client.post('/webhook/github', json={}, auth=('admin', 'password')).status_code == 403
        health = client.get('/health?project=private-repository').json()
        assert set(health) == {'status', 'version', 'zombie_count'}
        assert 'private-repository' not in json.dumps(health)
    with TestClient(create_web_app(Config(), registry, threading.Lock(), auth)) as client:
        assert client.post('/webhook/github', json={}).status_code == 403


def test_native_copilot_config_and_adapter_headers_use_host_specific_secrets():
    template = (INSTALLER.parent.parent / 'src/flaiwheel/templates/index.html').read_text()
    function = template[template.index('    async function updateConnectionConfigs() {'):template.index('    function showTab(')]
    script = '''const nodes = {};
global.document = {getElementById: id => nodes[id] || (nodes[id] = {replaceChildren(){}})};
global.api = async () => ({mcp_url:'https://remote.test/sse', web_url:'https://remote.test', mode:'remote', warning:'verify', bearer_required:true});
''' + function + '''
(async () => {
 await updateConnectionConfigs();
 console.log(JSON.stringify({copilot:JSON.parse(nodes['config-copilot'].textContent), vscode:JSON.parse(nodes['config-vscode'].textContent), desktop:JSON.parse(nodes['config-claude'].textContent)}));
})();'''
    result = subprocess.run(['node', '-e', script], text=True, capture_output=True, check=True)
    generated = json.loads(result.stdout)
    entry = generated['copilot']['mcpServers']['flaiwheel']
    assert entry['tools'] == ['*']
    assert entry['headers'] == {'Authorization': 'Bearer ${FLAIWHEEL_MCP_TOKEN}'}
    assert generated['vscode']['servers']['flaiwheel']['headers'] == {'Authorization': 'Bearer ${input:flaiwheel-token}'}
    args = generated['desktop']['mcpServers']['flaiwheel']['args']
    assert args[-2:] == ['--header', 'Authorization:${FLAIWHEEL_AUTH_HEADER}']
    assert ' ' not in args[-1]
