"""Impact evidence crosses the production Web auth and shared MCP-store boundary."""
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from flaiwheel.auth import AuthManager
from flaiwheel.bugfix_sharing import BugfixSharing
from flaiwheel.config import Config
from flaiwheel.server import create_mcp_server
from flaiwheel.telemetry import TelemetryStore
from flaiwheel.web import create_web_app


ADMIN = ("admin", "review-password")


class FakeRegistry:
    def __init__(self, root):
        self.contexts = {
            name: SimpleNamespace(
                name=name, indexer=Mock(),
                merged_config=SimpleNamespace(docs_path=str(root / name)),
            )
            for name in ("atlas", "beacon")
        }
        self.bugfix_sharing = BugfixSharing(self, root / "sharing.json")

    def get(self, name):
        return self.contexts.get(name)

    def all(self):
        return list(self.contexts.values())

    def resolve(self, name=None):
        return self.get(name or "atlas")

    def names(self):
        return list(self.contexts)


@pytest.fixture
def environment(tmp_path):
    from flaiwheel.connection import load_token

    config = Config(
        connection_mode="local", mcp_auth_required=True,
        mcp_token_file=str(tmp_path / "secrets" / "token"),
        docs_path=str(tmp_path / "docs"),
        vectorstore_path=str(tmp_path / "vectorstore"),
        git_repo_url="", git_auto_push=False,
    )
    auth = Mock(spec=AuthManager)
    auth.verify.side_effect = lambda user, password: (user, password) == ADMIN
    return SimpleNamespace(
        config=config, registry=FakeRegistry(tmp_path), auth=auth,
        bearer={"Authorization": "Bearer " + load_token(config, create=True)},
    )


@pytest.fixture
def web(environment):
    store = TelemetryStore(environment.config.vectorstore_path)
    app = create_web_app(
        environment.config, environment.registry, threading.Lock(),
        environment.auth, impact_store=store,
    )
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, store=store, **vars(environment))


def test_local_impact_read_uses_factory_local_auth_without_basic(web):
    response = web.client.get("/api/impact?project=atlas")
    assert response.status_code == 200
    metrics = response.json()
    assert metrics["project"] == "atlas"
    assert metrics["reuse"]["status"] == "not_assessed"
    assert metrics["effort_range"]["low_minutes"] is None
    web.auth.verify.assert_not_called()
    assert not web.store._events_path.exists()


@pytest.mark.parametrize("mode", ["local", "remote"])
def test_human_assessment_always_requires_valid_basic_admin(web, mode):
    web.config.connection_mode = mode
    url = "/api/impact/assessments/human?project=atlas"
    body = {"task_id": "task-review", "assessment": "useful",
            "effort_low_minutes": 5, "effort_high_minutes": 10}
    for options in ({}, {"headers": web.bearer}, {"auth": (ADMIN[0], "wrong")}):
        response = web.client.post(url, json=body, **options)
        assert response.status_code == 401
        assert response.headers["www-authenticate"].startswith("Basic")
        assert not web.store._events_path.exists()

    saved = web.client.post(url, json=body, auth=ADMIN)
    assert saved.status_code == 201
    assert saved.json()["persisted"] is True
    assert saved.json()["basis"] == "human_confirmed"
    web.auth.verify.assert_any_call(*ADMIN)
    reloaded = TelemetryStore(web.config.vectorstore_path)
    events = reloaded._iter_events("atlas")
    assert len(events) == 1
    assert events[0]["event_id"] == saved.json()["event_id"]
    assert events[0]["basis"] == "human_confirmed"
    assert reloaded.compute_impact_metrics("atlas")["reuse"]["basis_counts"] == {
        "human_confirmed": 1, "agent_reported": 0,
    }


@pytest.mark.parametrize("mode", ["local", "remote"])
def test_basic_credentials_do_not_promote_ordinary_assessment_to_human(web, mode):
    web.config.connection_mode = mode
    response = web.client.post(
        "/api/impact/assessments?project=atlas", auth=ADMIN,
        json={"task_id": "task-agent", "assessment": "useful"},
    )
    assert response.status_code == 201
    assert response.json()["basis"] == "agent_reported"
    if mode == "remote":
        web.auth.verify.assert_called_once_with(*ADMIN)
    events = web.store._iter_events("atlas")
    assert len(events) == 1
    assert events[0]["basis"] == "agent_reported"
    metrics = web.client.get("/api/impact?project=atlas", headers=web.bearer).json()
    assert metrics["reuse"]["basis_counts"] == {"human_confirmed": 0, "agent_reported": 1}


def test_remote_general_impact_routes_accept_bearer_but_not_unauthenticated_access(web):
    web.config.connection_mode = "remote"
    url = "/api/impact?project=atlas"
    body = {"task_id": "task-agent", "assessment": "useful"}
    assert web.client.get(url).status_code == 401
    assert web.client.post("/api/impact/assessments?project=atlas", json=body).status_code == 401
    assert not web.store._events_path.exists()
    assert web.client.get(url, headers=web.bearer).status_code == 200
    response = web.client.post(
        "/api/impact/assessments?project=atlas", json=body, headers=web.bearer,
    )
    assert response.status_code == 201
    assert response.json()["basis"] == "agent_reported"
    web.auth.verify.assert_not_called()


@pytest.mark.parametrize("method,path,body", [
    ("GET", "", None),
    ("POST", "/tasks", {"task_id": "task-missing"}),
    ("POST", "/assessments", {"task_id": "task-missing", "assessment": "useful"}),
    ("POST", "/assessments/human", {"task_id": "task-missing", "assessment": "useful"}),
    ("POST", "/ci-reports", {"task_id": "task-missing", "violations_fixed_before_merge": 1}),
])
def test_factory_rejects_unknown_projects_without_writing_events(web, method, path, body):
    response = web.client.request(
        method, "/api/impact" + path + "?project=missing-project", json=body, auth=ADMIN,
    )
    assert response.status_code == 404
    assert response.json() == {"detail": "Impact project not found"}
    assert not web.store._events_path.exists()
    assert web.registry.names() == ["atlas", "beacon"]


@pytest.mark.parametrize("query,project,days", [
    ("", "all", 30),
    ("?project=atlas&days=7", "atlas", 7),
])
def test_default_metrics_without_callback_have_unknown_estimates(environment, query, project, days):
    app = create_web_app(
        environment.config, environment.registry, threading.Lock(), environment.auth,
    )
    with TestClient(app) as client:
        response = client.get("/api/impact-metrics" + query)
        assert response.status_code == 200
        metrics = response.json()
        assert (metrics["project"], metrics["window_days"]) == (project, days)
        assert metrics["reuse"]["status"] == "not_assessed"
        assert metrics["reuse"]["coverage"] == {
            "assessed_tasks": 0, "total_tasks": 0, "label": "0 of 0 assessed",
        }
        assert metrics["effort_range"]["status"] == "not_assessed"
        for field in ("low_minutes", "high_minutes", "low_hours", "high_hours"):
            assert metrics["effort_range"][field] is None
        assert metrics["reported_duration"]["difference_minutes"] is None
        for field in ("regressions_avoided", "cycle_time_minutes_saved_observed",
                      "estimated_time_saved_minutes", "estimated_time_saved_hours"):
            assert metrics[field] is None
        assert metrics["assumptions"]["status"] == "unsupported"
        assert client.get("/api/impact?project=atlas").status_code == 404
        assert client.post("/api/impact/tasks?project=atlas", json={"task_id": "task"}).status_code == 404
    assert not Path(environment.config.vectorstore_path).exists()


def test_mcp_and_web_share_actual_store_and_metrics_callback(environment):
    from flaiwheel.impact_api import create_impact_router

    server = create_mcp_server(environment.config, environment.registry)
    assert isinstance(server.impact_store, TelemetryStore)
    server.impact_store.record_task("atlas", "task-shared")
    callback = Mock(wraps=server.get_impact_metrics)
    with patch("flaiwheel.web.create_impact_router", wraps=create_impact_router) as mount:
        app = create_web_app(
            environment.config, environment.registry, threading.Lock(), environment.auth,
            impact_store=server.impact_store, get_impact_metrics=callback,
        )
    assert mount.call_count == 1
    assert mount.call_args.args[0] is server.impact_store
    with TestClient(app) as client:
        initial = client.get("/api/impact?project=atlas")
        assert initial.status_code == 200
        assert initial.json()["reuse"]["coverage"]["total_tasks"] == 1
        saved = client.post(
            "/api/impact/assessments/human?project=atlas", auth=ADMIN,
            json={"task_id": "task-shared", "assessment": "useful",
                  "effort_low_minutes": 5, "effort_high_minutes": 10},
        )
        assert saved.status_code == 201
        metrics = server.get_impact_metrics(project="atlas", days=7)
        assert metrics["reuse"]["coverage"]["label"] == "1 of 1 assessed"
        assert metrics["reuse"]["basis_counts"] == {"human_confirmed": 1, "agent_reported": 0}
        assert (metrics["effort_range"]["low_minutes"], metrics["effort_range"]["high_minutes"]) == (5, 10)
        response = client.get("/api/impact-metrics?project=atlas&days=7")
        assert response.status_code == 200
        assert response.json() == metrics
        callback.assert_called_once_with(project="atlas", days=7)
    assert server.get_impact_metrics(project="beacon")["reuse"]["coverage"]["total_tasks"] == 0
    assert len(TelemetryStore(environment.config.vectorstore_path)._iter_events("atlas")) == 2
