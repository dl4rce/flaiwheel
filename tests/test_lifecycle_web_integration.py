"""Production Web factory integration for local human review and history search."""
import asyncio
import shutil
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from flaiwheel.config import Config
from flaiwheel.connection import load_token
from flaiwheel.web import create_web_app


@pytest.fixture
def web():
    root = Path.cwd() / (".lifecycle-web-test-" + uuid.uuid4().hex)
    root.mkdir()
    try:
        (root / "guide.md").write_text("---\nid: guide\nstatus: active\n---\n# Guide\nExact fact.\n")
        ctx = SimpleNamespace(
            name="one", merged_config=SimpleNamespace(docs_path=str(root)),
            index_lock=threading.Lock(), indexer=Mock(), quality_checker=Mock(),
            watcher=SimpleNamespace(push_pending=lambda: {"status": "disabled", "files": 0}),
        )
        registry = Mock()
        registry.get.side_effect = lambda name: ctx if name == "one" else None
        registry.resolve.side_effect = lambda name: ctx if name in (None, "one") else None
        cfg = Config(connection_mode="local", mcp_token_file=str(root / "token"))
        token = load_token(cfg, create=True)
        auth = Mock()
        auth.verify.side_effect = lambda user, password: user == "admin" and password == "correct-password"
        app = create_web_app(cfg, registry, threading.Lock(), auth)
        with TestClient(app) as client:
            yield SimpleNamespace(client=client, ctx=ctx, config=cfg, app=app, token=token)
    finally:
        shutil.rmtree(root)


def payload(client):
    result = client.get("/api/knowledge/document?project=one&path=guide.md")
    assert result.status_code == 200
    doc = result.json()["document"]
    return {"path": doc["path"], "expected_revision": doc["revision"],
            "expected_review_heads": doc["review_heads"], "decision": "verify",
            "reason": "Compared the exact displayed source"}


@pytest.mark.parametrize("peer", ["127.0.0.1", "::1", "172.17.0.1"])
def test_local_review_never_trusts_peer_or_bearer(web, peer):
    body = payload(web.client)

    async def check():
        transport = httpx.ASGITransport(app=web.app, client=(peer, 1))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            for headers in ({}, {"Authorization": "Bearer " + web.token}):
                result = await client.post("/api/knowledge/reviews?project=one", json=body, headers=headers)
                assert result.status_code in (401, 403)
                assert result.headers["www-authenticate"] == 'Basic realm="Flaiwheel"'
            result = await client.post("/api/knowledge/reviews?project=one", json=body,
                                       auth=("admin", "wrong-password"))
            assert result.status_code == 401
    asyncio.run(check())
    history = web.client.get("/api/knowledge/history?project=one&path=guide.md").json()
    assert history["events"] == []


def test_basic_review_binds_exact_revision_and_heads_and_username(web):
    body = payload(web.client)
    response = web.client.post("/api/knowledge/reviews?project=one", json=body,
                               auth=("admin", "correct-password"))
    assert response.status_code == 201
    assert response.json()["event"]["actor"] == "admin"
    assert response.json()["persisted"] is True
    stale = web.client.post("/api/knowledge/reviews?project=one", json=body,
                            auth=("admin", "correct-password"))
    assert stale.status_code == 409
    body = payload(web.client)
    (Path(web.ctx.merged_config.docs_path) / "guide.md").write_text("# Changed source\n")
    assert web.client.post("/api/knowledge/reviews?project=one", json=body,
                           auth=("admin", "correct-password")).status_code == 409


def test_panel_is_included_and_only_known_script_is_served(web):
    page = web.client.get("/")
    assert page.status_code == 200
    assert 'id="knowledge-panel"' in page.text
    assert "<!-- KNOWLEDGE_PANEL -->" not in page.text
    assert '<script src="/knowledge-panel.js"></script>' in page.text
    script = web.client.get("/knowledge-panel.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    assert "window.loadKnowledgePanel" in script.text
    for path in ("/templates/knowledge-panel.html", "/templates/auth.py", "/token", "/knowledge-panel.js/token"):
        assert web.client.get(path).status_code == 404
    web.config.connection_mode = "remote"
    assert web.client.get("/knowledge-panel.js").status_code == 401
    assert web.client.get("/knowledge-panel.js", auth=("admin", "correct-password")).status_code == 200
    assert web.token not in page.text + script.text


@pytest.mark.parametrize("historical", [None, False, True])
def test_web_search_forwards_history_only_when_requested_and_preserves_metadata(web, historical):
    results = [{"source": "guide.md", "text": "Exact fact", "lifecycle": "deprecated",
                "verification": "needs_review", "warnings": ["Historical knowledge"],
                "document_revision": "a" * 64, "current": False}]
    web.ctx.indexer.search.return_value = results
    body = {"query": "fact", "top_k": 3, "type_filter": "docs"}
    if historical is not None:
        body["historical"] = historical
    response = web.client.post("/api/search?project=one", json=body)
    assert response.status_code == 200
    assert response.json() == {"query": "fact", "count": 1, "results": results}
    options = {"historical": True} if historical else {}
    web.ctx.indexer.search.assert_called_once_with(query="fact", top_k=3, type_filter="docs", **options)


def test_legacy_bootstrap_routes_still_available(web):
    report = web.client.get("/api/bootstrap/report?project=one")
    assert report.status_code == 200
    assert report.json()["proposed_actions"] == []
    result = web.client.post("/api/bootstrap/execute?project=one", json={"actions": []})
    assert result.status_code == 400
    assert "Run analyze first" in result.json()["detail"]
    assert web.client.get("/api/connection").status_code == 200
