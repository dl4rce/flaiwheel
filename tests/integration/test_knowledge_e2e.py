"""Production lifecycle contract, without Git providers or mocked embeddings.

Run only after the parent supplies a lifecycle-ready production image::

    FLAIWHEEL_KNOWLEDGE_E2E=1 FLAIWHEEL_E2E_IMAGE=<image> python -m pytest \
        tests/integration/test_knowledge_e2e.py -q

The shared harness owns all containers/volumes. Reviews are persisted locally;
no remote is configured, so this suite makes no Git push claim.
"""
from __future__ import annotations

import asyncio
import hashlib
import os

import pytest

from local_service import LocalService


pytestmark = pytest.mark.skipif(
    os.environ.get("FLAIWHEEL_KNOWLEDGE_E2E") != "1",
    reason="opt-in production knowledge lifecycle Web/MCP E2E",
)


@pytest.fixture(scope="module", params=["local", "remote"])
def knowledge_service(request):
    if not os.environ.get("FLAIWHEEL_E2E_IMAGE"):
        pytest.fail("Set FLAIWHEEL_E2E_IMAGE to the supplied lifecycle-ready image")
    # The feature-specific opt-in authorizes the shared production harness too.
    with pytest.MonkeyPatch.context() as environment:
        environment.setenv("FLAIWHEEL_LOCAL_E2E", "1")
        with LocalService(connection_mode=request.param) as service:
            yield service


def _detail(service, project, path):
    document = service.api("GET", "/api/knowledge/document", params={
        "project": project, "path": path,
    })["document"]
    assert document["path"] == path
    assert document["revision"] == hashlib.sha256(document["content"].encode()).hexdigest()
    assert document["review_heads"] == sorted(document["review_heads"])
    return document


def _review_body(snapshot, decision="verify"):
    return {
        "path": snapshot["path"],
        "expected_revision": snapshot["revision"],
        "expected_review_heads": snapshot["review_heads"],
        "decision": decision,
        "reason": "Human checked the full displayed synthetic document and event snapshot.",
    }


def _review(service, project, snapshot, decision="verify", *, expected=201):
    result = service.api("POST", "/api/knowledge/reviews", _review_body(snapshot, decision),
                         params={"project": project}, expected=expected)
    if expected == 201:
        assert result["persisted"] is True
        assert result["event"]["actor"] == "admin"
        assert result["event"]["revision"] == snapshot["revision"]
        assert result["event"]["decision"] == decision
        assert result["push"]["status"] == "disabled"
        assert result["push"]["files"] == 0
    return result


def _history(service, project, path):
    result = service.api("GET", "/api/knowledge/history", params={
        "project": project, "path": path,
    })
    assert result["warnings"] == []
    return result["events"]


def _web_search(service, project, marker, path, *, present):
    result = service.api("POST", "/api/search", {"query": marker, "top_k": 10},
                         params={"project": project})
    matches = [item for item in result["results"] if item["source"] == path]
    assert bool(matches) is present
    assert result["count"] == len(result["results"])
    return matches


async def _write(service, project, title, marker, edition):
    async with service.mcp_session(project=project) as session:
        written = await service.call_tool(session, "write_best_practice", {
            "title": title,
            "context": "Synthetic knowledge lifecycle test; disposable project only.",
            "rule": f"{marker} {edition}. Review the exact displayed revision before using this rule.",
            "rationale": "Revision-bound human reviews must survive restarts without a Git remote.",
            "project": project,
        })
        assert "Saved and indexed:" in written
        assert "Auto-push: disabled" in written
        return written


async def _mcp_search(service, project, marker, path, *, present, historical=False, flag=None):
    async with service.mcp_session(project=project) as session:
        result = await service.call_tool(session, "search_docs", {
            "query": marker, "project": project, "historical": historical, "top_k": 10,
        })
        assert (path in result) is present
        if present:
            assert marker in result
        if flag:
            assert flag in result.lower(), result
        return result


async def _propose(service, project, path):
    async with service.mcp_session(project=project) as session:
        tools = (await session.list_tools()).tools
        by_name = {tool.name: tool for tool in tools}
        assert "propose_knowledge_review" in by_name
        assert "historical" in by_name["search_docs"].inputSchema["properties"]
        assert not any("confirm" in name or name in {"review_knowledge", "verify_knowledge"}
                       for name in by_name)
        await service.call_tool(session, "propose_knowledge_review", {
            "path": path, "reason": "Synthetic upstream behavior may have changed.",
            "evidence": "Disposable integration observation; requires human assessment.",
            "project": project,
        })


def test_knowledge_review_search_revision_and_restart(knowledge_service):
    service = knowledge_service
    project = "synthetic-knowledge"
    marker = "Amethystcorianderzenith"
    title = f"{marker} lifecycle rule"
    assert service.create_project(project)["status"] == "success"
    written = asyncio.run(_write(service, project, title, marker, "Initial synthetic edition"))
    documents = service.api("GET", "/api/knowledge", params={"project": project})["documents"]
    matching = [item for item in documents if marker.lower() in item["path"].lower()]
    assert len(matching) == 1
    path = matching[0]["path"]
    assert path in written
    initial = _detail(service, project, path)
    assert initial["lifecycle"] == "active"
    assert initial["verification"] == "unverified"
    assert initial["review_heads"] == []
    assert "Initial synthetic edition" in initial["content"]

    # Disable the client's default Basic credentials: otherwise httpx can replace
    # the explicit bearer header and silently turn this into an admin request.
    before_auth = _history(service, project, path)
    for headers in ({}, {"Authorization": f"Bearer {service.token}"}):
        response = service.client.post(
            "/api/knowledge/reviews", params={"project": project},
            json=_review_body(initial), headers=headers, auth=None,
        )
        assert response.status_code in {401, 403}
    assert _history(service, project, path) == before_auth

    _review(service, project, initial)
    verified = _detail(service, project, path)
    assert verified["verification"] == "verified"
    assert verified["revision"] == initial["revision"]
    assert verified["review_heads"] != initial["review_heads"]
    _web_search(service, project, marker, path, present=True)
    asyncio.run(_mcp_search(service, project, marker, path, present=True))

    # Editing a verified document expires its old attestation, even when the
    # production writer has already indexed the new text under the same slug.
    rewritten = asyncio.run(_write(service, project, title, marker, "Updated active edition"))
    assert path in rewritten
    active_edit = _detail(service, project, path)
    assert active_edit["revision"] != verified["revision"]
    assert active_edit["review_heads"] == verified["review_heads"]
    assert active_edit["lifecycle"] == "active"
    assert active_edit["verification"] == "unverified"
    _review(service, project, verified, expected=409)
    reindexed = service.api("POST", "/api/reindex", params={"project": project})
    assert reindexed.get("status") != "error"
    assert _detail(service, project, path)["verification"] == "unverified"
    _review(service, project, active_edit)
    verified = _detail(service, project, path)
    assert verified["verification"] == "verified"

    asyncio.run(_propose(service, project, path))
    proposed = _detail(service, project, path)
    assert proposed["lifecycle"] == "active"
    assert proposed["verification"] == "needs_review"
    assert proposed["revision"] == verified["revision"]
    assert proposed["review_heads"] != verified["review_heads"]
    assert _history(service, project, path)[-1]["kind"] == "proposal"
    _web_search(service, project, marker, path, present=True)
    asyncio.run(_mcp_search(service, project, marker, path, present=True))

    history_before_conflict = _history(service, project, path)
    _review(service, project, verified, expected=409)
    assert _history(service, project, path) == history_before_conflict
    _review(service, project, proposed, "outdated")
    outdated = _detail(service, project, path)
    assert outdated["lifecycle"] == "deprecated"
    # No reindex here: search must consult the live review state immediately.
    _web_search(service, project, marker, path, present=False)
    asyncio.run(_mcp_search(service, project, marker, path, present=False))
    asyncio.run(_mcp_search(service, project, marker, path, present=True,
                            historical=True, flag="deprecated"))

    # Same title overwrites exactly the same slug through the production writer.
    rewritten = asyncio.run(_write(service, project, title, marker, "Revised synthetic edition"))
    assert path in rewritten
    edited = _detail(service, project, path)
    assert edited["revision"] != outdated["revision"]
    assert edited["review_heads"] == outdated["review_heads"]
    assert edited["verification"] != "verified"
    assert edited["lifecycle"] == "deprecated"
    assert "Revised synthetic edition" in edited["content"]
    stale_revision = {**edited, "revision": outdated["revision"]}
    history_before_conflict = _history(service, project, path)
    _review(service, project, stale_revision, expected=409)
    assert _history(service, project, path) == history_before_conflict
    reindexed = service.api("POST", "/api/reindex", params={"project": project})
    assert reindexed.get("status") != "error"
    _web_search(service, project, marker, path, present=False)
    asyncio.run(_mcp_search(service, project, marker, path, present=True,
                            historical=True, flag="deprecated"))

    # Even recreation and reindex cannot erase the unresolved invalidation.
    before_restart = _history(service, project, path)
    service.recreate()
    assert _history(service, project, path) == before_restart
    persisted = _detail(service, project, path)
    assert persisted["revision"] == edited["revision"]
    assert persisted["lifecycle"] == "deprecated"
    _web_search(service, project, marker, path, present=False)
    _review(service, project, persisted)
    current = _detail(service, project, path)
    assert current["lifecycle"] == "active"
    assert current["verification"] == "verified"
    _web_search(service, project, marker, path, present=True)
    asyncio.run(_mcp_search(service, project, marker, path, present=True))

    audit = _history(service, project, path)
    assert [event["kind"] for event in audit].count("proposal") == 1
    assert [event["decision"] for event in audit if event["kind"] == "review"] == [
        "verify", "verify", "outdated", "verify",
    ]
    service.recreate()
    assert _history(service, project, path) == audit
    restored = _detail(service, project, path)
    assert restored["revision"] == current["revision"]
    assert restored["review_heads"] == current["review_heads"]
    assert restored["verification"] == "verified"
    _web_search(service, project, marker, path, present=True)
    asyncio.run(_mcp_search(service, project, marker, path, present=True))
