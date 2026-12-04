"""Connection help is optional and reflects the actual endpoint, not its label."""
import json
import inspect
from pathlib import Path
import subprocess
from unittest.mock import patch

from bs4 import BeautifulSoup
import pytest

TEMPLATE = Path(__file__).parents[1] / "src/flaiwheel/templates/index.html"


def test_client_instructions_are_closed_and_address_is_visible():
    soup = BeautifulSoup(TEMPLATE.read_text(), "html.parser")
    instructions = soup.find(id="connection-setup")
    assert instructions.name == "details" and not instructions.has_attr("open")
    assert soup.find(id="connection-mcp").find_parent("details") is None
    assert soup.find(id="config-copilot").find_parent("details", id="connection-setup")
    assert instructions.find(id="connection-trust").name == "details"
    assert instructions.find(id="connection-auth-help").name == "details"


def test_task_navigation_and_operations_are_both_reachable_without_expanding_settings():
    soup = BeautifulSoup(TEMPLATE.read_text(), "html.parser")
    nav = soup.select_one('nav[aria-label="Page sections"]')
    links = {link.get_text(" ", strip=True): link.get("href") for link in nav.find_all("a")}
    assert links["Impact"] == "#impact-panel"
    assert links["Operations"] == "#maintenance-settings"
    assert soup.find(id="maintenance-settings").name == "details"
    assert not soup.find(id="maintenance-settings").has_attr("open")
    project_bar = soup.select_one(".project-bar")
    assert project_bar.find(id="top-health")
    assert project_bar.find(id="top-version")
    assert project_bar.find(id="top-sync")
    assert project_bar.select_one('a[href="#maintenance-settings"]')


def test_fastapi_native_telemetry_accepts_current_logger_call_shape():
    try:
        from opentelemetry import _logs
    except ImportError:
        pytest.skip("OpenTelemetry is optional outside the full installation")
    inspect.signature(_logs.get_logger).bind("fastapi", "1.0.0", None)


def test_local_embedding_function_uses_entrypoint_cache_when_present(tmp_path, monkeypatch):
    from flaiwheel import __main__ as main
    from flaiwheel.config import Config

    cached = tmp_path / "sentence-transformers_all-MiniLM-L6-v2"
    cached.mkdir()
    monkeypatch.setenv("SENTENCE_TRANSFORMERS_HOME", str(tmp_path))
    with patch("chromadb.utils.embedding_functions.SentenceTransformerEmbeddingFunction") as factory:
        main._create_embedding_fn(Config(embedding_model="all-MiniLM-L6-v2"))
    factory.assert_called_once_with(model_name=str(cached))


@pytest.mark.parametrize("mode,url,bearer,ca,expected", [
    ("legacy", "https://server.example:8081/sse", False, "/api/connection/ca.pem", "No MCP bearer configured"),
    ("remote", "https://server.example/sse", True, None, "Bearer token required"),
    ("local", "http://localhost:8081/sse", False, None, "No MCP bearer configured"),
])
def test_summary_uses_real_tls_and_auth_settings(mode, url, bearer, ca, expected):
    source = TEMPLATE.read_text()
    function = source[source.index("    async function updateConnectionConfigs() {"):source.index("    async function copyConnectionAddress() {")]
    metadata = {"mode": mode, "mcp_url": url, "web_url": "http://localhost:8080", "bearer_required": bearer,
                "ca_download": ca, "warning": "Review configured deployment", "ca_fingerprint": "AA:BB" if ca else None}
    script = '''const nodes = {};
global.document = {getElementById: id => nodes[id] || (nodes[id] = {replaceChildren(){}, appendChild(){}}), createElement: () => ({})};
global.api = async () => (METADATA);
'''.replace("METADATA", json.dumps(metadata)) + function + '''
(async () => {await updateConnectionConfigs(); console.log(JSON.stringify({mode:nodes['connection-mode'].textContent, auth:nodes['connection-auth'].textContent, summary:nodes['connection-summary'].textContent, entry:JSON.parse(nodes['config-copilot'].textContent)}));})();
'''
    result = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    assert result["auth"] == expected
    assert result["mode"] == ("HTTPS" if url.startswith("https:") else "HTTP")
    assert ("headers" in result["entry"]["mcpServers"]["flaiwheel"]) is bearer
    if ca:
        assert "private CA" in result["summary"]
    assert "Connected" not in result["summary"]


def test_copy_address_reports_denied_clipboard_without_claiming_success():
    source = TEMPLATE.read_text()
    function = source[source.index("    async function copyConnectionAddress() {"):source.index("    function showTab(")]
    script = '''const nodes = {'connection-mcp':{textContent:'https://example.test/sse'},'connection-copy-status':{}};
global.document = {getElementById:id=>nodes[id]};
global.navigator = {clipboard:{writeText:async()=>{throw new Error('denied')}}};
''' + function + '''
(async()=>{await copyConnectionAddress();console.log(nodes['connection-copy-status'].textContent)})();
'''
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout
    assert "clipboard access is unavailable" in result
    assert "copied" not in result


def test_legacy_connection_uses_page_hostname_without_forwarded_header_rewrite():
    import threading
    from unittest.mock import Mock
    from fastapi.testclient import TestClient
    from flaiwheel.config import Config
    from flaiwheel.web import create_web_app

    app = create_web_app(Config(connection_mode="legacy", sse_tls_auto=True), Mock(), threading.Lock(), Mock())
    with TestClient(app, base_url="http://192.0.2.10:8080") as client:
        data = client.get("/api/connection", headers={"X-Forwarded-Host": "other.invalid"}, auth=("admin", "test-password")).json()
    assert data["mcp_url"] == "https://192.0.2.10:8081/sse"
    assert data["web_url"] == "http://192.0.2.10:8080"
    assert data["bearer_required"] is False


def test_canonical_connection_addresses_override_display_hostname():
    from flaiwheel.config import Config
    from flaiwheel.connection import connection_info
    cfg = Config(external_mcp_url="https://canonical.example/mcp/sse", external_web_url="https://canonical.example")
    assert connection_info(cfg, hostname="other.example")["mcp_url"] == cfg.external_mcp_url
    assert connection_info(Config(), hostname="::1")["mcp_url"] == "http://[::1]:8081/sse"
