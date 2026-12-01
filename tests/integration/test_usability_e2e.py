"""Task-focused workflows with synthetic large catalogs and real local embeddings."""
import asyncio
import json
import os

import httpx
import pytest
from bs4 import BeautifulSoup

from usability_service import UsabilityService

pytestmark = pytest.mark.skipif(
    os.environ.get("FLAIWHEEL_USABILITY_E2E") != "1",
    reason="opt-in real Docker task-focused usability regression",
)


@pytest.fixture(scope="module")
def production():
    with pytest.MonkeyPatch.context() as environment:
        environment.setenv("FLAIWHEEL_LOCAL_E2E", "1")
        with UsabilityService() as service:
            yield service


def test_large_catalog_attention_paging_and_disclosure(production):
    service = production
    fixture = service.seed_scale()
    project = fixture.project
    catalog = service.api("GET", "/api/knowledge/catalog", params={"project": project})
    assert catalog["counts"]["all"] == 1000
    assert catalog["counts"]["unverified"] == 1000
    assert catalog["items"] == [] and catalog["counts"]["attention"] == 0
    first = service.api("GET", "/api/knowledge/catalog", params={"project": project, "filter": "all"})
    assert len(first["items"]) == 25
    assert all("content" not in item and "proposals" not in item for item in first["items"])
    paths, page = [], first
    while True:
        paths += [item["path"] for item in page["items"]]
        if not page["next_cursor"]:
            break
        page = service.api("GET", "/api/knowledge/catalog", params={
            "project": project, "filter": "all", "cursor": page["next_cursor"],
        })
    assert len(paths) == len(set(paths)) == 1000
    service.search("Syntheticquartz0500", project=project)
    service.api("POST", "/api/knowledge/proposals", {
        "path": fixture.paths[0], "reason": "Check this synthetic instruction", "evidence": "Generated review evidence",
    }, params={"project": project}, expected=201)
    pending = service.api("GET", "/api/knowledge/catalog", params={"project": project})
    assert pending["total"] == 1 and pending["items"][0]["path"] == fixture.paths[0]
    service.api("GET", "/api/knowledge/catalog", params={
        "project": project, "filter": "all", "cursor": first["next_cursor"],
    }, expected=409)
    soup = BeautifulSoup(service.client.get("/").text, "html.parser")
    assert not soup.find(id="connection-setup").has_attr("open")
    assert soup.find(id="connection-mcp").find_parent("details") is None
    assert not soup.find(id="bugfix-sharing-advanced").has_attr("open")
    assert not soup.find(id="facts-add-details").has_attr("open")
    assert not soup.find(id="facts-advanced").has_attr("open")
    assert "Assumptions: 2.5" not in soup.get_text()
    service.fixture = fixture


def test_project_learning_and_evidence_numbers_are_task_scoped(production):
    service = production
    fixture = service.fixture
    a, b, c = fixture.projects[:3]
    for source in (b, c):
        settings = service.api("GET", "/api/bugfix-learning", params={"project": source})
        service.api("PUT", "/api/bugfix-learning", {
            "expected_revision": settings["revision"], "read_from": [], "allow_as_source": True,
        }, params={"project": source})
    settings = service.api("GET", "/api/bugfix-learning", params={"project": a})
    chosen = [item["project"] for item in settings["available_sources"] if item["available"]]
    assert set(chosen) == {b, c}
    saved = service.api("PUT", "/api/bugfix-learning", {
        "expected_revision": settings["revision"], "read_from": chosen,
    }, params={"project": a})
    assert set(saved["read_from"]) == {b, c}
    saved = service.api("PUT", "/api/bugfix-learning", {
        "expected_revision": saved["revision"], "read_from": [b],
    }, params={"project": a})
    assert saved["read_from"] == [b]
    assert service.api("GET", "/api/bugfix-sharing")["enabled"] is True
    service.create_project("usability-new")
    settings = service.api("GET", "/api/bugfix-learning", params={"project": a})
    assert settings["read_from"] == [b]
    before = service.api("GET", "/api/impact", params={"project": a})
    assert before["effort_range"]["low_minutes"] is None
    assert before["reuse"]["status"] == "not_assessed"
    assessment = {"task_id": "synthetic-task-1", "assessment": "useful", "scenario": "solution"}
    for _ in range(2):
        service.api("POST", "/api/impact/assessments/human", assessment, params={"project": a}, expected=201)
    metrics = service.api("GET", "/api/impact", params={"project": a})
    assert metrics["reuse"]["useful_tasks"] == 1
    assert metrics["effort_range"]["low_minutes"] == 15
    assert metrics["effort_range"]["high_minutes"] == 60
    assert metrics["reuse"]["coverage"]["total_tasks"] == 1
    assert metrics["regressions_avoided"] is None
    service.api("POST", "/api/impact/ci-reports", {
        "task_id": "synthetic-task-1", "violations_found": 2, "violations_fixed_before_merge": 1,
        "cycle_time_baseline_minutes": 10.0, "cycle_time_actual_minutes": 20.0,
    }, params={"project": a}, expected=201)
    metrics = service.api("GET", "/api/impact", params={"project": a})
    assert metrics["findings"]["reported_fixed"] == 1
    assert metrics["reported_duration"]["difference_minutes"] == -10
    assert metrics["effort_range"]["low_minutes"] == 15
    with httpx.Client(base_url=service.web_url, verify=service.verify, trust_env=False) as agent:
        assert agent.post("/api/impact/assessments/human", params={"project": a}, json=assessment).status_code == 401
        assert agent.post("/api/impact/assessments/human", params={"project": a}, json={**assessment, "basis": "human_confirmed"}).status_code in (401, 422)
    created = service.api("POST", "/api/facts", {
        "subject": "service:synthetic-payments", "predicate": "endpoint", "object": "https://payments.example.invalid",
        "environment": "test",
    }, params={"project": a}, expected=201)
    assert created["verification"] == "unverified"
    assert service.api("GET", "/api/facts", params={"project": a, "view": "system"})["facts"][0]["last_confirmed_at"] is None
    service.recreate()
    assert service.api("GET", "/api/bugfix-learning", params={"project": a})["read_from"] == [b]
    assert service.api("GET", "/api/impact", params={"project": a})["reuse"]["useful_tasks"] == 1
    assert service.api("GET", "/api/knowledge/catalog", params={"project": a})["total"] == 1
    async def verify_mcp():
        async with service.mcp_session(project=a) as session:
            text = await service.call_tool(session, "search_docs", {"query": "Syntheticquartz0500", "project": a})
            assert "Syntheticquartz0500" in text
    asyncio.run(verify_mcp())
