"""Opt-in structured facts against the actual production Web/MCP service.

Run only after building the feature-ready image:
FLAIWHEEL_FACTS_E2E=1 FLAIWHEEL_E2E_IMAGE=<image> python -m pytest \
    tests/integration/test_facts_e2e.py -q

Uses disposable LocalService volumes and generated assertions only. No model,
indexer, lifecycle, graph, HTTP or MCP component is replaced with a test double.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import os

import pytest

from local_service import LocalService


pytestmark = pytest.mark.skipif(
    os.environ.get("FLAIWHEEL_FACTS_E2E") != "1",
    reason="opt-in production facts Web/MCP E2E; requires a feature-ready image",
)


@pytest.fixture(scope="module")
def facts_service():
    if not os.environ.get("FLAIWHEEL_E2E_IMAGE"):
        pytest.fail("FLAIWHEEL_FACTS_E2E=1 requires FLAIWHEEL_E2E_IMAGE")
    # The feature-specific opt-in also authorizes the shared harness safety gate.
    with pytest.MonkeyPatch.context() as environment:
        environment.setenv("FLAIWHEEL_LOCAL_E2E", "1")
        with LocalService() as service:
            yield service


def _facts(service, project, **filters):
    response = service.api("GET", "/api/facts", params={"project": project, **filters})
    assert response["project"] == project
    assert response["truncated"] is False
    return {fact["id"]: fact for fact in response["facts"]}


def _create(service, project, **assertion):
    result = service.api("POST", "/api/facts", assertion, expected=201,
                         params={"project": project})
    assert result["persisted"] is True
    assert result["indexed"] is True, result.get("index_error")
    assert result["chunks"] > 0
    assert result["verification"] == "unverified"
    return result


def _detail(service, project, path):
    return service.api("GET", "/api/knowledge/document", params={
        "project": project, "path": path})["document"]


def _review(service, project, path, decision, **options):
    displayed = _detail(service, project, path)
    result = service.api("POST", "/api/knowledge/reviews", {
        "path": path,
        "expected_revision": displayed["revision"],
        "expected_review_heads": displayed["review_heads"],
        "decision": decision,
        "reason": "Human-admin review of generated disposable E2E assertions only.",
        **options,
    }, expected=201, params={"project": project})
    assert result["persisted"] is True
    return _detail(service, project, path)


def _search_fact(service, project, marker, path, verification):
    found = service.search(marker, project=project)
    matching = [result for result in found["results"] if result["source"] == path]
    assert matching, "Normal production search must return the indexed fact document"
    assert all(result["verification"] == verification for result in matching)
    assert all(result["type"] == "infrastructure-fact" for result in matching)


async def _mcp_search(service, project, marker, path):
    async with service.mcp_session(project=project) as session:
        found = await service.call_tool(session, "search_docs", {
            "query": marker, "project": project, "top_k": 10})
        assert marker in found
        assert path in found


def _utc(value):
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert instant.utcoffset().total_seconds() == 0
    return instant.astimezone(timezone.utc)


def test_facts_production_temporal_review_conflicts_impact_and_restart(facts_service):
    service = facts_service
    project, foreign_project = "synthetic-facts", "synthetic-facts-foreign"
    for name in (project, foreign_project):
        assert service.create_project(name)["status"] == "success"
    config = service.api("GET", "/api/config")["config"]
    assert config["embedding_provider"] == "local"
    assert config["embedding_model"] == "all-MiniLM-L6-v2"

    subject = "synthetic-service-cobalt"
    shared = {"subject": subject, "predicate": "endpoint", "environment": "prod"}
    old_marker, new_marker = "Cobaltfactsoldquartz", "Cobaltfactsnewquartz"
    old = _create(service, project, **shared,
                  object=f"https://old.example.invalid/{old_marker}",
                  observed_at="2026-01-02T03:04:05.123456+02:00",
                  valid_from="2026-01-02T03:04:05.123456+02:00",
                  valid_to="2026-02-02T03:04:05.654321+02:00")
    old_before = _detail(service, project, old["path"])
    new = _create(service, project, **shared,
                  object=f"https://new.example.invalid/{new_marker}",
                  observed_at="2026-02-03T03:04:05.000001Z",
                  depends_on=[subject], replaces=[old["id"]])
    assert old["id"] != new["id"]
    # Same graph target in another checkout must never enter this project's impact.
    foreign = _create(service, foreign_project, **shared,
                      object="https://foreign.example.invalid/Foreignfactsquartz",
                      depends_on=[old["id"]], replaces=[old["id"]])

    current = _facts(service, project)
    assert set(current) == {old["id"], new["id"]}
    assert all(fact["verification"] == "unverified" for fact in current.values())
    assert _detail(service, project, old["path"])["revision"] == old_before["revision"]
    assert _detail(service, project, old["path"])["content"] == old_before["content"]
    assert current[new["id"]]["valid_from"] is None
    assert current[new["id"]]["valid_to"] is None
    assert current[new["id"]]["replaces"] == [old["id"]]
    assert _utc(current[old["id"]]["observed_at"]) == datetime(
        2026, 1, 2, 1, 4, 5, 123456, tzinfo=timezone.utc)
    assert _utc(current[old["id"]]["valid_to"]) == datetime(
        2026, 2, 2, 1, 4, 5, 654321, tzinfo=timezone.utc)
    assert _facts(service, project, environment="staging") == {}

    for marker, fact in ((old_marker, old), (new_marker, new)):
        _search_fact(service, project, marker, fact["path"], "unverified")
        asyncio.run(_mcp_search(service, project, marker, fact["path"]))

    # Exact microsecond boundaries: inclusive start and exclusive end, in UTC.
    for instant, expected in (
        ("2026-01-02T01:04:05.123455Z", set()),
        ("2026-01-02T01:04:05.123456Z", {old["id"]}),
        ("2026-02-02T01:04:05.654320Z", {old["id"]}),
        ("2026-02-02T01:04:05.654321Z", set()),
        ("2026-02-03T03:04:05.000001Z", set()),
    ):
        assert set(_facts(service, project, as_of=instant)) == expected

    conflicts = service.api("GET", "/api/facts/conflicts", params={"project": project})
    assert conflicts["conflicts"] == []
    assert service.api("GET", "/api/facts/conflicts", params={
        "project": project, "predicate": "unconfigured-other-predicate"})["conflicts"] == []
    candidates = service.api("GET", "/api/facts/conflicts", params={
        "project": project, "predicate": "endpoint", "environment": "prod"})
    assert candidates["truncated"] is False
    assert len(candidates["conflicts"]) == 1
    candidate = candidates["conflicts"][0]
    assert set(candidate["fact_ids"]) == {old["id"], new["id"]}
    assert candidate["certainty"] == "possible"
    assert (candidate["subject"], candidate["predicate"], candidate["environment"]) == (
        subject, "endpoint", "prod")
    assert _facts(service, project) == current, "Conflict proposals must not mutate assertions"

    impact = service.api("GET", "/api/facts/impact", params={
        "project": project, "entity": old["id"]})["impact"]
    assert set(impact["entity_ids"]) == {new["id"]}
    assert foreign["id"] not in impact["entity_ids"]
    assert impact["truncated"] is False
    bounded = service.api("GET", "/api/facts/impact", params={
        "project": project, "entity": old["id"], "max_depth": 0})["impact"]
    assert bounded == {"entity_ids": [], "truncated": True}
    assert set(service.api("GET", "/api/facts/impact", params={
        "project": project, "entity": subject})["impact"]["entity_ids"]) == {new["id"]}

    for marker, fact in ((old_marker, old), (new_marker, new)):
        verified = _review(service, project, fact["path"], "verify")
        assert verified["verification"] == "verified"
        _search_fact(service, project, marker, fact["path"], "verified")
    assert all(fact["verification"] == "verified" for fact in _facts(service, project).values())

    invalidated = _review(service, project, old["path"], "outdated", replacement=new["path"])
    assert invalidated["lifecycle"] == "superseded"
    assert set(_facts(service, project)) == {new["id"]}
    historical = _facts(service, project, historical=True)
    assert set(historical) == {old["id"], new["id"]}
    assert historical[old["id"]]["lifecycle"] == "superseded"
    assert historical[new["id"]]["valid_from"] is None
    assert historical[new["id"]]["valid_to"] is None
    assert set(_facts(service, project, historical=True,
                      as_of="2026-01-02T01:04:05.123456Z")) == {old["id"]}
    assert _facts(service, project, as_of="2026-01-02T01:04:05.123456Z") == {}
    assert _detail(service, project, old["path"])["content"] == old_before["content"]
    history = service.api("GET", "/api/knowledge/history", params={
        "project": project, "path": old["path"]})
    assert history["events"], "Explicit review history must remain available"
    found = service.api("POST", "/api/search", {"query": old_marker, "top_k": 10},
                        params={"project": project})
    assert all(result["source"] != old["path"] for result in found["results"])
    _search_fact(service, project, new_marker, new["path"], "verified")

    service.recreate()

    assert _facts(service, project, historical=True) == historical
    assert set(_facts(service, project)) == {new["id"]}
    assert service.api("GET", "/api/knowledge/history", params={
        "project": project, "path": old["path"]}) == history
    assert service.api("GET", "/api/facts/impact", params={
        "project": project, "entity": old["id"]})["impact"] == impact
    assert set(_facts(service, foreign_project)) == {foreign["id"]}
    assert set(_facts(service, project, historical=True,
                      as_of="2026-01-02T01:04:05.123456Z")) == {old["id"]}
    assert _facts(service, project, as_of="2026-01-02T01:04:05.123456Z") == {}
    found = service.api("POST", "/api/search", {"query": old_marker, "top_k": 10},
                        params={"project": project})
    assert all(result["source"] != old["path"] for result in found["results"])
    _search_fact(service, project, new_marker, new["path"], "verified")
    asyncio.run(_mcp_search(service, project, new_marker, new["path"]))


def test_facts_production_four_mcp_tools(facts_service):
    service = facts_service
    project, foreign_project = "synthetic-mcp-facts", "synthetic-mcp-facts-foreign"
    for name in (project, foreign_project):
        assert service.create_project(name)["status"] == "success"

    async def exercise():
        async with service.mcp_session(project=project) as session:
            async def call(name, **arguments):
                result = json.loads(await service.call_tool(session, name, arguments))
                assert "error" not in result, result
                assert result["project"] == arguments.get("project", project)
                return result

            shared = {
                "subject": "synthetic-mcp-service-jade",
                "predicate": "endpoint",
                "environment": "prod",
                "observed_at": "2026-03-01T10:00:00Z",
                "valid_from": "2026-03-01T10:00:00Z",
                "valid_to": "2026-04-01T10:00:00Z",
            }
            first = await call("create_knowledge_fact", **shared,
                               object="https://first.example.invalid/Jademcpfirstquartz")
            second = await call("create_knowledge_fact", **shared,
                                object="https://second.example.invalid/Jademcpsecondquartz",
                                depends_on=[first["id"]])
            foreign = await call("create_knowledge_fact", **shared,
                                 object="https://foreign.example.invalid/Jademcpforeignquartz",
                                 depends_on=[first["id"]], project=foreign_project)
            for fact in (first, second, foreign):
                assert fact["persisted"] is True
                assert fact["indexed"] is True, fact.get("index_error")
                assert fact["chunks"] > 0
                assert fact["verification"] == "unverified"
            assert first["id"] != second["id"]

            listed = await call("list_knowledge_facts", environment="prod")
            assert listed["truncated"] is False
            facts = {fact["id"]: fact for fact in listed["facts"]}
            assert set(facts) == {first["id"], second["id"]}
            for fact in facts.values():
                assert fact["verification"] == "unverified"
                assert fact["subject"] == shared["subject"]
                assert fact["predicate"] == shared["predicate"]
                assert fact["environment"] == shared["environment"]
                for key in ("observed_at", "valid_from", "valid_to"):
                    assert _utc(fact[key]) == _utc(shared[key])
            assert facts[second["id"]]["depends_on"] == [first["id"]]
            assert (await call("list_knowledge_facts", environment="staging"))["facts"] == []
            assert len((await call("list_knowledge_facts",
                                   as_of=shared["valid_from"]))["facts"]) == 2
            assert (await call("list_knowledge_facts", as_of=shared["valid_to"]))["facts"] == []

            assert (await call("fact_conflicts"))["conflicts"] == []
            assert (await call("fact_conflicts",
                               single_valued_predicates=["unconfigured-other-predicate"]))["conflicts"] == []
            conflicts = await call("fact_conflicts", single_valued_predicates=["endpoint"],
                                   environment="prod")
            assert conflicts["truncated"] is False
            assert len(conflicts["conflicts"]) == 1
            candidate = conflicts["conflicts"][0]
            assert set(candidate["fact_ids"]) == {first["id"], second["id"]}
            assert candidate["certainty"] == "overlap"
            assert (candidate["subject"], candidate["predicate"], candidate["environment"]) == (
                shared["subject"], "endpoint", "prod")

            impact = await call("fact_impact", entity=first["id"])
            assert impact["entity"] == first["id"]
            assert impact["impact"] == {"entity_ids": [second["id"]], "truncated": False}
            bounded = await call("fact_impact", entity=first["id"], max_depth=0)
            assert bounded["impact"] == {"entity_ids": [], "truncated": True}
            assert await call("list_knowledge_facts", environment="prod") == listed
            foreign_list = await call("list_knowledge_facts", project=foreign_project)
            assert {fact["id"] for fact in foreign_list["facts"]} == {foreign["id"]}
            # Explicit project overrides above must not change this SSE session's binding.
            assert await call("list_knowledge_facts", environment="prod") == listed

        return first, second

    first, second = asyncio.run(exercise())
    assert set(_facts(service, project)) == {first["id"], second["id"]}
    for fact, marker in ((first, "Jademcpfirstquartz"), (second, "Jademcpsecondquartz")):
        _search_fact(service, project, marker, fact["path"], "unverified")
