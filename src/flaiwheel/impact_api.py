"""Standalone impact evidence router; the parent owns registration and auth.

Mount create_impact_router(store, require_auth, require_admin_review). General
access can report tasks, CI findings and agent assessments. Human confirmation
is granted only by the separate admin-review dependency, never request JSON.
GET /api/impact exposes the same evidence contract as compute_impact_metrics;
the existing /api/impact-metrics callback may continue to use that method.
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from .telemetry import MAX_DURATION_MINUTES, MAX_EFFORT_MINUTES, MAX_FINDINGS, TelemetryStore


class _SafeRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def safe_handler(request):
            try:
                return await handler(request)
            except RequestValidationError:
                return JSONResponse(status_code=422, content={"detail": "Invalid impact request"})

        return safe_handler


class TaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    task_id: str = Field(min_length=1, max_length=200)


class AssessmentRequest(TaskRequest):
    assessment: Literal["useful", "not_useful", "not_assessed"]
    effort_low_minutes: float | None = Field(default=None, ge=0, le=MAX_EFFORT_MINUTES, allow_inf_nan=False)
    effort_high_minutes: float | None = Field(default=None, ge=0, le=MAX_EFFORT_MINUTES, allow_inf_nan=False)
    scenario: Literal["lookup", "context", "solution", "debug"] | None = None


class CIReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    task_id: str | None = Field(default=None, min_length=1, max_length=200)
    violations_found: int = Field(default=0, ge=0, le=MAX_FINDINGS)
    violations_blocking: int = Field(default=0, ge=0, le=MAX_FINDINGS)
    violations_fixed_before_merge: int = Field(default=0, ge=0, le=MAX_FINDINGS)
    cycle_time_baseline_minutes: float | None = Field(default=None, ge=0, le=MAX_DURATION_MINUTES, allow_inf_nan=False)
    cycle_time_actual_minutes: float | None = Field(default=None, ge=0, le=MAX_DURATION_MINUTES, allow_inf_nan=False)


def _call(operation):
    try:
        return operation()
    except (ValueError, TypeError, OverflowError):
        raise HTTPException(422, "Invalid impact request") from None
    except OSError:
        raise HTTPException(503, "Impact storage unavailable") from None


def _receipt(event):
    return {"persisted": True, "project": event["project"],
            "task_id": event.get("task_id"), "event_id": event["event_id"],
            "timestamp": event["timestamp"], "basis": event.get("basis")}


def create_impact_router(store: TelemetryStore, require_auth, require_admin_review,
                         project_exists=None):
    """Return an unregistered router; optional project_exists rejects unknown names."""
    router = APIRouter(prefix="/api/impact", tags=["impact"], route_class=_SafeRoute)

    def project_name(project):
        name = _call(lambda: store._identity(project))
        if project_exists is not None and not project_exists(name):
            raise HTTPException(404, "Impact project not found")
        return name

    @router.get("")
    def metrics(project: str = Query(..., min_length=1, max_length=200),
                days: int = Query(30, ge=1, le=365), _user=Depends(require_auth)):
        name = project_name(project)
        return _call(lambda: store.compute_impact_metrics(name, days))

    @router.post("/tasks", status_code=201)
    def task(body: TaskRequest, project: str = Query(..., min_length=1, max_length=200),
             _user=Depends(require_auth)):
        name = project_name(project)
        return _receipt(_call(lambda: store.record_task(name, body.task_id)))

    def assess(body, project, human=False):
        name = project_name(project)
        return _receipt(_call(lambda: store.record_assessment(
            name, **body.model_dump(), human_confirmed=human)))

    @router.post("/assessments", status_code=201)
    def assessment(body: AssessmentRequest,
                   project: str = Query(..., min_length=1, max_length=200),
                   _user=Depends(require_auth)):
        return assess(body, project)

    @router.post("/assessments/human", status_code=201)
    def human_assessment(body: AssessmentRequest,
                         project: str = Query(..., min_length=1, max_length=200),
                         _admin=Depends(require_admin_review)):
        return assess(body, project, human=True)

    @router.post("/ci-reports", status_code=201)
    def ci_report(body: CIReportRequest,
                  project: str = Query(..., min_length=1, max_length=200),
                  _user=Depends(require_auth)):
        name = project_name(project)
        return _receipt(_call(lambda: store.record_ci_report(name, **body.model_dump())))

    return router
