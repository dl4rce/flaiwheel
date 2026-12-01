"""Impact HTTP evidence must never accept client claims of human provenance."""
import secrets

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.testclient import TestClient

from flaiwheel.impact_api import create_impact_router
from flaiwheel.telemetry import TelemetryStore


@pytest.fixture
def api(tmp_path):
    store = TelemetryStore(str(tmp_path))
    basic = HTTPBasic(auto_error=False)

    def require_auth(request: Request):
        if request.headers.get("authorization") not in ("Bearer agent", "Basic YWRtaW46cmV2aWV3"):
            raise HTTPException(401, "Authentication required")
        return "authorized"

    def require_admin(credentials: HTTPBasicCredentials | None = Depends(basic)):
        if credentials is None or not secrets.compare_digest(credentials.username, "admin") or not secrets.compare_digest(credentials.password, "review"):
            raise HTTPException(401, "Administrator credentials required")
        return "admin"

    app = FastAPI()
    app.include_router(create_impact_router(store, require_auth, require_admin,
                                            project_exists=lambda name: name in {"one", "two"}))
    with TestClient(app) as client:
        yield client, store


AGENT = {"Authorization": "Bearer agent"}
ADMIN = {"Authorization": "Basic YWRtaW46cmV2aWV3"}


def test_authenticated_routes_and_separate_human_boundary(api):
    client, store = api
    body = {"task_id": "BUG-123", "assessment": "useful", "scenario": "context"}
    for path in ("/tasks", "/assessments", "/assessments/human", "/ci-reports"):
        assert client.post("/api/impact" + path + "?project=one", json=body).status_code == 401
    assert client.get("/api/impact?project=one").status_code == 401
    assert client.post("/api/impact/assessments/human?project=one", json=body, headers=AGENT).status_code == 401
    agent = client.post("/api/impact/assessments?project=one", json=body, headers=AGENT)
    assert agent.status_code == 201
    assert agent.json()["basis"] == "agent_reported"
    ordinary_basic = client.post("/api/impact/assessments?project=one", json=body, headers=ADMIN)
    assert ordinary_basic.json()["basis"] == "agent_reported"
    human = client.post("/api/impact/assessments/human?project=one", json=body, headers=ADMIN)
    assert human.status_code == 201
    assert human.json()["basis"] == "human_confirmed"
    metrics = client.get("/api/impact?project=one", headers=AGENT).json()
    assert metrics["reuse"]["coverage"]["label"] == "1 of 1 assessed"
    assert metrics["reuse"]["basis_counts"] == {"human_confirmed": 1, "agent_reported": 0}
    assert metrics["effort_range"]["low_minutes"] == 5
    assert len(store._iter_events("one")) == 3


@pytest.mark.parametrize("claim", [{"basis": "human_confirmed"}, {"human_confirmed": True},
    {"actor": "human"}, {"timestamp": "2099-01-01T00:00:00Z"}, {"event_id": "chosen"}])
def test_body_cannot_claim_provenance_or_server_order(api, claim):
    client, store = api
    body = {"task_id": "issue", "assessment": "useful", **claim}
    response = client.post("/api/impact/assessments?project=one", headers=AGENT, json=body)
    assert response.status_code == 422
    assert not store._events_path.exists()


def test_ci_optional_task_fields_and_corrections_are_deduplicated(api):
    client, _ = api
    report = {"task_id": "issue", "violations_fixed_before_merge": 2,
              "cycle_time_baseline_minutes": 10, "cycle_time_actual_minutes": 30}
    for _ in range(2):
        assert client.post("/api/impact/ci-reports?project=one", headers=AGENT, json=report).status_code == 201
    assert client.post("/api/impact/tasks?project=one", headers=AGENT, json={"task_id": "issue"}).status_code == 201
    metrics = client.get("/api/impact?project=one", headers=AGENT).json()
    assert metrics["reuse"]["coverage"]["total_tasks"] == 1
    assert metrics["findings"]["reported_fixed"] == 2
    assert metrics["reported_duration"]["difference_minutes"] == -20
    assert metrics["reported_duration"]["count"] == 1
    assert metrics["effort_range"]["high_hours"] is None


@pytest.mark.parametrize("body", [
    {"task_id": "secret-fragment", "assessment": "invalid-secret"},
    {"task_id": "", "assessment": "useful"},
    {"task_id": " ", "assessment": "useful"},
    {"task_id": "issue", "assessment": "useful", "effort_low_minutes": -1, "effort_high_minutes": 5},
    {"task_id": "issue", "assessment": "useful", "effort_low_minutes": 5},
    {"task_id": "issue", "assessment": "useful", "effort_low_minutes": 10, "effort_high_minutes": 5},
    {"task_id": "issue", "assessment": "not_assessed", "scenario": "debug"},
    {"task_id": "issue", "assessment": "useful", "scenario": "debug", "effort_low_minutes": 5},
])
def test_validation_is_bounded_and_does_not_echo_inputs(api, body):
    client, store = api
    response = client.post("/api/impact/assessments?project=one", headers=AGENT, json=body)
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid impact request"}
    assert not store._events_path.exists()


def test_bad_window_and_unknown_projects_cannot_write_orphan_metrics(api):
    client, store = api
    for days in (0, -1, 366, "secret-fragment"):
        response = client.get(f"/api/impact?project=one&days={days}", headers=AGENT)
        assert response.status_code == 422
        assert "secret-fragment" not in response.text
    for path, body in (("/tasks", {"task_id": "issue"}),
                       ("/assessments", {"task_id": "issue", "assessment": "useful"}),
                       ("/ci-reports", {})):
        assert client.post("/api/impact" + path + "?project=unknown", headers=AGENT, json=body).status_code == 404
    assert client.get("/api/impact?project=unknown", headers=AGENT).status_code == 404
    assert not store._events_path.exists()


def test_storage_failure_is_sanitized(api, monkeypatch):
    client, store = api
    def fail(*args, **kwargs):
        raise OSError("private-path-secret")
    monkeypatch.setattr(store, "record_task", fail)
    response = client.post("/api/impact/tasks?project=one", headers=AGENT, json={"task_id": "issue"})
    assert response.status_code == 503
    assert "private-path-secret" not in response.text
