"""Run: FLAIWHEEL_LOCAL_E2E=1 FLAIWHEEL_E2E_IMAGE=<image> python -m pytest
 tests/integration/test_local_service.py -q

The image must be built from the feature-ready checkout before opting in.
Each mode owns fresh volumes, downloading the real MiniLM model independently.
"""
import asyncio
import json
import os

import httpx
import pytest

from local_service import LocalService

pytestmark = pytest.mark.skipif(
    os.environ.get("FLAIWHEEL_LOCAL_E2E") != "1",
    reason="opt-in isolated production Docker Web/MCP E2E (real model download)",
)


@pytest.fixture(scope="module", params=["local", "remote"])
def local_service(request):
    service = LocalService(connection_mode=request.param)
    try:
        yield service.start()
    finally:
        service.close()


async def write_and_search(service, project, marker):
    async with service.mcp_session(project=project) as session:
        tools = await session.list_tools()
        assert {"search_docs", "write_best_practice", "set_project"} <= {
            tool.name for tool in tools.tools}
        written = await service.call_tool(session, "write_best_practice", {
            "title": f"{marker} synthetic integration rule",
            "context": "Generated dummy documentation in the disposable integration project only.",
            "rule": f"{marker} keeps synthetic knowledge isolated in dedicated test volumes. "
                    "Search must use the downloaded local embedding model, never a mocked index.",
            "rationale": "Separate generated documents make lifecycle, sharing and facts tests repeatable.",
            "project": project,
        })
        assert marker.lower() in written.lower()
        found = await service.call_tool(session, "search_docs", {"query": marker, "project": project})
        assert marker in found


async def read_after_restart(service, project, marker):
    async with service.mcp_session(project=project) as session:
        found = await service.call_tool(session, "search_docs", {"query": marker, "project": project})
        assert marker in found
        stats = await service.call_tool(session, "get_index_stats", {"project": project})
        assert "all-MiniLM-L6-v2" in stats


def test_production_index_search_write_and_restart(local_service):
    service = local_service
    project = "synthetic-baseline"
    marker = "Cobaltmarigoldquartz"
    assert service.client.get("/").status_code == 200
    config = service.api("GET", "/api/config")["config"]
    assert config["embedding_provider"] == "local"
    assert config["embedding_model"] == "all-MiniLM-L6-v2"
    assert service.create_project(project)["status"] == "success"
    asyncio.run(write_and_search(service, project, marker))
    indexed = service.api("POST", "/api/reindex", params={"project": project})
    assert indexed.get("status") != "error"
    service.search(marker, project=project)
    before = service.api("GET", "/api/stats", params={"project": project})
    assert before["total_chunks"] > 0

    service.recreate()

    projects = service.api("GET", "/api/projects")["projects"]
    assert any(item["name"] == project for item in projects)
    after = service.api("GET", "/api/stats", params={"project": project})
    assert after["total_chunks"] == before["total_chunks"]
    service.search(marker, project=project)
    asyncio.run(read_after_restart(service, project, marker))


def test_production_remote_auth_and_tls(local_service):
    service = local_service
    if service.connection_mode != "remote":
        pytest.skip("Remote mode enforces auth; local mode intentionally accepts Docker gateway peers")
    with httpx.Client(verify=service.verify, trust_env=False, timeout=15) as anonymous:
        for headers in ({}, {"X-Forwarded-For": "127.0.0.1"},
                        {"Authorization": "Bearer invalid-synthetic-token"}):
            assert anonymous.get(service.web_url + "/", headers=headers).status_code == 401
            assert anonymous.get(service.mcp_url, headers=headers).status_code == 401
            assert anonymous.post(service.mcp_url.rsplit("/sse", 1)[0] + "/messages/",
                                  headers=headers, json={}).status_code == 401
        assert anonymous.get(service.web_url + "/", auth=("admin", "invalid-password")).status_code == 401
        assert anonymous.get(service.web_url + "/", headers={
            "Authorization": f"Bearer {service.token}"}).status_code == 200
        for url in (service.web_url + "/", service.mcp_url):
            try:
                response = anonymous.get(url.replace("https://", "http://"))
            except httpx.HTTPError:
                continue
            assert response.status_code >= 400, "TLS listener unexpectedly accepted plaintext HTTP"

    # The disposable CA must be explicitly trusted, not verify=False.
    with httpx.Client(trust_env=False, timeout=15) as untrusted:
        for url in (service.web_url + "/health", service.mcp_url):
            with pytest.raises(httpx.TransportError):
                untrusted.get(url)

    with httpx.Client(verify=service.verify, trust_env=False, timeout=15) as webhooks:
        assert webhooks.post(service.web_url + "/webhook/github", json={}).status_code == 401
        assert webhooks.post(service.web_url + "/webhook/github", json={},
                             auth=("admin", service.password)).status_code != 401
    metadata = service.api("GET", "/api/connection")
    config = service.api("GET", "/api/config")
    encoded = json.dumps({"metadata": metadata, "config": config})
    assert metadata["mode"] == "remote"
    assert metadata["web_url"] == service.web_url
    assert metadata["mcp_url"] == service.mcp_url
    assert metadata["bearer_required"] is True
    assert service.token not in encoded
    assert service.password not in encoded
    assert service._password_hash not in encoded
    assert "PRIVATE KEY" not in encoded

    async def benign_session():
        async with service.mcp_session() as session:
            assert (await session.list_tools()).tools
            await service.call_tool(session, "get_active_project")

    asyncio.run(benign_session())
