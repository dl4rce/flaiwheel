"""Disposable production sharing contract with real local embeddings and MCP.

Run only after building the feature-ready production image::

    FLAIWHEEL_SHARING_E2E=1 FLAIWHEEL_E2E_IMAGE=<image> python -m pytest \
        tests/integration/test_bugfix_sharing_e2e.py -q

The shared LocalService owns all containers/volumes and publishes loopback only.
Only generated dummy projects/documents are used; no existing knowledge, Git
provider, external service, embedding stub, or container exec is involved.
"""
from __future__ import annotations

import asyncio
import json
import os

import httpx
import pytest

from local_service import LocalService

pytestmark = pytest.mark.skipif(
    os.environ.get("FLAIWHEEL_SHARING_E2E") != "1",
    reason="opt-in disposable production bugfix sharing Web/MCP E2E",
)

A, B, C = "synthetic-sharing-a", "synthetic-sharing-b", "synthetic-sharing-c"
MARKERS = {
    A: "Cobaltmarigoldquartz",
    B: "Amberwillowzircon",
    C: "Violetcedarberyl",
}
ARCHITECTURE = "Indigomagnoliasapphire"
WRITE_MARKER = "Silverjunipertopaz"
QUERY = "synthetic queue retry cache regression " + " ".join(MARKERS.values())


@pytest.fixture(scope="module")
def sharing_service():
    # The feature-specific opt-in authorizes the reusable harness, without
    # requiring callers to know its separate baseline-suite environment flag.
    with pytest.MonkeyPatch.context() as environment:
        environment.setenv("FLAIWHEEL_LOCAL_E2E", "1")
        with LocalService(connection_mode="local") as service:
            yield service


def policy(service):
    return service.api("GET", "/api/bugfix-sharing")


def configure(service, *, enabled=True, source_opt_ins=None, destinations=None,
              expected=200):
    return service.api("PUT", "/api/bugfix-sharing", {
        "enabled": enabled,
        "expected_revision": policy(service)["revision"],
        "source_opt_ins": source_opt_ins if source_opt_ins is not None else [B, C],
        "destinations": destinations if destinations is not None else {A: [B], B: [C]},
    }, expected=expected)


def search(service, project=A, *, local_only=False):
    result = service.api("POST", "/api/bugfix-search", {
        "query": QUERY, "top_k": 50, "local_only": local_only,
    }, params={"project": project})
    assert result["errors"] == []
    assert result["warnings"] == []
    assert len(result["results"]) <= 50
    for hit in result["results"]:
        assert hit["type"] == "bugfix"
        assert hit["source"].startswith("bugfix-log/")
        assert hit["source_project"] in {A, B, C}
        assert hit["sharing"] == ("local" if hit["source_project"] == project else "shared")
        assert hit["rrf_score"] > 0
    assert ARCHITECTURE not in json.dumps(result)
    return result


def assert_sources(result, expected):
    assert {hit["source_project"] for hit in result["results"]} == set(expected)
    encoded = json.dumps(result)
    for project, marker in MARKERS.items():
        assert (marker in encoded) == (project in expected)


def documents(service, project):
    return service.api("GET", "/api/knowledge", params={"project": project})["documents"]


async def write_bugfix(service, session, project, marker):
    arguments = {
        "title": f"{marker} synthetic queue retry cache regression",
        "root_cause": f"{marker}: generated dummy queue reused a stale retry cache entry.",
        "solution": f"{marker}: clear the synthetic cache before retrying the dummy queue.",
        "lesson_learned": f"{marker}: isolate disposable fixtures and regression checks.",
        "tags": "synthetic,integration,sharing",
    }
    if project is not None:
        arguments["project"] = project
    written = await service.call_tool(session, "write_bugfix_summary", arguments)
    assert marker.lower() in written.lower()
    return written


async def seed(service):
    async with service.mcp_session(project=A) as session:
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        assert {"search_bugfixes", "write_bugfix_summary", "write_architecture_doc"} <= tools.keys()
        scope = tools["search_bugfixes"].inputSchema["properties"]["scope"]
        assert scope["default"] == "configured"
        for project, marker in MARKERS.items():
            await write_bugfix(service, session, project, marker)
        written = await service.call_tool(session, "write_architecture_doc", {
            "title": f"{ARCHITECTURE} synthetic queue retry cache regression",
            "overview": f"{ARCHITECTURE}: dummy queue architecture, not a bugfix.",
            "decisions": f"{ARCHITECTURE}: this generated design must never cross bugfix sharing.",
            "trade_offs": f"{ARCHITECTURE}: synthetic design avoids any real user documents.",
            "project": B,
        })
        assert ARCHITECTURE.lower() in written.lower()
        # Prove the negative type-filter assertion has an actually indexed control.
        found = await service.call_tool(session, "search_docs", {
            "query": ARCHITECTURE, "top_k": 50, "project": B,
        })
        assert ARCHITECTURE in found


async def mcp_search(service, *, project=None, scope=None):
    async with service.mcp_session(project=A) as session:
        arguments = {"query": QUERY, "top_k": 50}
        if project is not None:
            arguments["project"] = project
        if scope is not None:
            arguments["scope"] = scope
        result = await service.call_tool(session, "search_bugfixes", arguments)
        assert ARCHITECTURE not in result
        return result


def test_production_directional_sharing_lifecycle_restart_and_name_reuse(sharing_service):
    service = sharing_service
    assert service.client.get("/").status_code == 200
    config = service.api("GET", "/api/config")["config"]
    assert config["embedding_provider"] == "local"
    assert config["embedding_model"] == "all-MiniLM-L6-v2"
    for project in (A, B, C):
        assert service.create_project(project)["status"] == "success"
    asyncio.run(seed(service))

    initial = policy(service)
    assert initial["enabled"] is False
    assert initial["source_opt_ins"] == []
    assert initial["destinations"] == {}
    assert {A, B, C} <= set(initial["projects"])
    assert_sources(search(service), {A})
    local = asyncio.run(mcp_search(service))
    assert MARKERS[A] in local
    assert MARKERS[B] not in local and MARKERS[C] not in local

    # A configured grant without the source's opt-in is rejected atomically.
    configure(service, source_opt_ins=[], destinations={A: [B]}, expected=400)
    assert policy(service) == initial
    body = {"enabled": True, "source_opt_ins": [B, C], "destinations": {A: [B], B: [C]},
            "expected_revision": initial["revision"]}
    for invalid in ({key: value for key, value in body.items() if key != "expected_revision"},
                    {**body, "expected_revision": "not-a-revision"}):
        service.api("PUT", "/api/bugfix-sharing", invalid, expected=422)
    assert policy(service) == initial
    with httpx.Client(base_url=service.web_url, trust_env=False, timeout=30) as anonymous:
        for headers in ({}, {"Authorization": "Bearer invalid-synthetic-token"}):
            denied = anonymous.put("/api/bugfix-sharing", json=body, headers=headers)
            assert denied.status_code in {401, 403}
        denied = anonymous.put("/api/bugfix-sharing", json=body, auth=("admin", "wrong-password"))
        assert denied.status_code in {401, 403}
    assert policy(service) == initial

    disabled = configure(service, enabled=False)
    assert disabled["enabled"] is False
    assert_sources(search(service), {A})
    configured = configure(service)
    assert configured["enabled"] is True
    assert configured["source_opt_ins"] == [B, C]
    assert configured["destinations"] == {A: [B], B: [C]}
    assert configured["revision"] != disabled["revision"]

    # A second admin revokes A's grant after the first admin loaded its draft.
    stale_draft = {key: configured[key] for key in ("enabled", "source_opt_ins", "destinations")}
    stale_draft["expected_revision"] = configured["revision"]
    revoked = configure(service, destinations={B: [C]})
    assert revoked["revision"] != configured["revision"]
    service.api("PUT", "/api/bugfix-sharing", stale_draft, expected=409)
    assert policy(service) == revoked
    assert_sources(search(service), {A})
    # Deliberately reload/review before granting again; never retry the stale draft.
    configured = configure(service)
    assert_sources(search(service), {A, B})
    assert_sources(search(service, B), {B, C})
    assert_sources(search(service, C), {C})
    assert_sources(search(service, local_only=True), {A})

    default = asyncio.run(mcp_search(service))
    explicit = asyncio.run(mcp_search(service, project=A, scope="configured"))
    for result in (default, explicit):
        assert MARKERS[A] in result and MARKERS[B] in result
        assert MARKERS[C] not in result
        assert A in result and B in result  # Human-readable result provenance.
    narrowed = asyncio.run(mcp_search(service, scope="local"))
    assert MARKERS[A] in narrowed
    assert MARKERS[B] not in narrowed and MARKERS[C] not in narrowed
    from_b = asyncio.run(mcp_search(service, project=B))
    assert MARKERS[B] in from_b and MARKERS[C] in from_b
    assert MARKERS[A] not in from_b

    async def write_active_a():
        async with service.mcp_session(project=A) as session:
            await service.call_tool(session, "search_bugfixes", {
                "query": QUERY, "top_k": 50, "project": B,
            })
            await write_bugfix(service, session, None, WRITE_MARKER)
            found = await service.call_tool(session, "search_bugfixes", {
                "query": WRITE_MARKER, "top_k": 50, "scope": "local",
            })
            assert WRITE_MARKER in found

    before = {project: {doc["path"] for doc in documents(service, project)} for project in (A, B, C)}
    asyncio.run(write_active_a())
    after = {project: {doc["path"] for doc in documents(service, project)} for project in (A, B, C)}
    assert len(after[A] - before[A]) == 1
    assert after[B] == before[B] and after[C] == before[C]

    service.recreate()
    assert policy(service) == configured
    assert_sources(search(service), {A, B})
    assert MARKERS[B] in asyncio.run(mcp_search(service))

    # Review the exact revision and event heads displayed by the production API.
    candidates = [doc for doc in documents(service, B)
                  if doc["path"].startswith("bugfix-log/")]
    assert len(candidates) == 1
    path = candidates[0]["path"]
    detail = service.api("GET", "/api/knowledge/document", params={"project": B, "path": path})["document"]
    review = service.api("POST", "/api/knowledge/reviews", {
        "path": path, "expected_revision": detail["revision"],
        "expected_review_heads": detail["review_heads"], "decision": "outdated",
        "reason": "Synthetic regression intentionally retired by the disposable integration admin.",
    }, params={"project": B}, expected=201)
    assert review["persisted"] is True
    assert_sources(search(service), {A})
    assert MARKERS[B] not in asyncio.run(mcp_search(service))

    assert service.api("DELETE", f"/api/projects/{B}")["status"] == "success"
    pruned = policy(service)
    assert B not in pruned["source_opt_ins"]
    assert B not in pruned["destinations"]
    assert all(B not in sources for sources in pruned["destinations"].values())
    assert B not in pruned["projects"]
    assert service.create_project(B)["status"] == "success"

    async def rewrite_b():
        async with service.mcp_session(project=B) as session:
            await write_bugfix(service, session, B, "Coppermapleopal")
            own = await service.call_tool(session, "search_bugfixes", {
                "query": "Coppermapleopal", "top_k": 50, "scope": "local",
            })
            assert "Coppermapleopal" in own

    asyncio.run(rewrite_b())
    assert_sources(search(service), {A})
    assert "Coppermapleopal" not in asyncio.run(mcp_search(service))
    service.recreate()
    assert policy(service)["destinations"] == pruned["destinations"]
    assert policy(service)["source_opt_ins"] == pruned["source_opt_ins"]
    assert_sources(search(service), {A})
