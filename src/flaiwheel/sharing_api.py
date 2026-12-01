"""Bugfix-sharing HTTP adapter; the caller registers it and supplies authentication.

GET/PUT /api/bugfix-learning?project=NAME read/merge one project's checklist and
optional own source permission. Empty selections mean local only; saving sources
automatically activates that destination without resuming unrelated legacy pauses.
GET/PUT /api/bugfix-sharing retain the full-policy compatibility contract.
Both PUTs require expected_revision from a loaded snapshot (stale writes return409),
plus explicit Basic credentials and the caller's authenticating admin dependency;
require_auth alone (including bearer/local trust) never permits policy changes.
POST /api/bugfix-search?project=NAME accepts query/top_k/local_only only and
returns results/errors/warnings, preserving the core's source_project provenance.

Use the SAME BugfixSharing instance throughout the application. Parent deletion
integration MUST call sharing.prune_project(name) BEFORE registry.remove(name),
under sharing._lock across both operations, and abort deletion if persistence
fails. Name-based grants otherwise survive deletion/recreation. This adapter
neither binds a session project nor changes ordinary/context search behavior.
"""
from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from .bugfix_sharing import MAX_TOP_K, LocalSearchError, PolicyConflict


class _SafeRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def safe_handler(request):
            try:
                return await handler(request)
            except RequestValidationError:
                return JSONResponse(status_code=422, content={"detail": "Invalid bugfix sharing request"})

        return safe_handler


class SharingPolicyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    enabled: bool
    source_opt_ins: list[str]
    destinations: dict[str, list[str]]


class LearningRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    read_from: list[str]
    allow_as_source: bool = False


class BugfixSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    query: str = Field(min_length=1, max_length=10000)
    top_k: int = Field(default=5, ge=1, le=MAX_TOP_K)
    local_only: bool = False


def create_sharing_router(registry, sharing, require_admin_review, require_auth):
    """Build an unregistered router; injected dependencies own credential checking."""
    router = APIRouter(tags=["bugfix-sharing"], route_class=_SafeRoute)

    def snapshot():
        # The core has no public warning accessor. Read it with the policy lock
        # so a failed load cannot be displayed as a healthy disabled policy.
        with sharing._lock:
            policy = sharing.snapshot()
            projects = sorted(ctx.name for ctx in registry.all())
            known = set(projects)
            warnings = [sharing._warning] if sharing._warning else []
            sources = [name for name in policy.source_opt_ins if name in known]
            destinations = {
                name: [source for source in grants if source in sources]
                for name, grants in policy.destinations if name in known
            }
            if (len(sources) != len(policy.source_opt_ins)
                    or destinations != {name: list(grants) for name, grants in policy.destinations}):
                warnings.append("Sharing policy references missing projects; unavailable grants are ignored.")
            value = {"revision": policy.revision, "enabled": policy.enabled, "source_opt_ins": sources,
                     "destinations": destinations, "projects": projects, "warnings": warnings}
            if policy.version == 2:
                value.update(version=2, paused_destinations=list(policy.paused_destinations))
            return value

    def basic_admin(request, username):
        scheme, _, credentials = request.headers.get("authorization", "").partition(" ")
        if (scheme.lower() != "basic" or not credentials.strip()
                or not isinstance(username, str) or not username.strip()
                or username.strip().lower() in {"bearer", "local", "localhost"}):
            raise HTTPException(403, "Authenticated Basic administrator required")

    def learning_snapshot(project):
        with sharing._lock:
            value = snapshot()
            if project not in value["projects"]:
                raise ValueError("Unknown destination project")
            policy = sharing.snapshot()
            paused = set(policy.paused_destinations)
            if not policy.enabled:
                paused.update(value["destinations"])
            active = {name: grants if name not in paused else []
                      for name, grants in value["destinations"].items()}
            read_from = active.get(project, [])
            migration = None
            if policy.version == 1 and not policy.enabled and any(value["destinations"].values()):
                migration = ("Sharing was globally paused. Saving changes only this project's learning. "
                             "Other projects' previous selections remain paused until individually reviewed and saved.")
            return {
                "revision": value["revision"], "project": project, "read_from": read_from,
                "allow_as_source": project in value["source_opt_ins"],
                "available_sources": [
                    {"project": source, "available": source in value["source_opt_ins"],
                     "selected": source in read_from,
                     "reason": (None if source in value["source_opt_ins"] else
                                "Source has not allowed other projects to learn from it.")}
                    for source in value["projects"] if source != project
                ],
                "overview": [
                    {"project": name, "read_from": active.get(name, []),
                     "paused_read_from": value["destinations"].get(name, []) if name in paused else [],
                     "allow_as_source": name in value["source_opt_ins"]}
                    for name in value["projects"]
                ],
                "warnings": value["warnings"], "migration_notice": migration,
            }

    @router.get("/api/bugfix-learning")
    def get_learning(project: str = Query(..., min_length=1, max_length=200),
                     _user=Depends(require_auth)):
        try:
            return learning_snapshot(project)
        except ValueError:
            raise HTTPException(400, "Unknown learning project") from None
        except Exception:
            raise HTTPException(500, "Learning settings unavailable") from None

    @router.put("/api/bugfix-learning")
    def put_learning(body: LearningRequest, request: Request,
                     project: str = Query(..., min_length=1, max_length=200),
                     username=Depends(require_admin_review)):
        basic_admin(request, username)
        try:
            with sharing._lock:
                sharing.save_learning(project, **body.model_dump(exclude_unset=True))
                return learning_snapshot(project)
        except PolicyConflict:
            raise HTTPException(409, "Sharing policy changed; reload before saving") from None
        except ValueError:
            raise HTTPException(400, "Invalid learning settings: selected sources must independently allow sharing") from None
        except Exception:
            raise HTTPException(500, "Learning settings could not be saved") from None

    @router.get("/api/bugfix-sharing")
    def get_policy(_user=Depends(require_auth)):
        try:
            return snapshot()
        except Exception:
            raise HTTPException(500, "Sharing policy unavailable") from None

    @router.put("/api/bugfix-sharing")
    def put_policy(body: SharingPolicyRequest, request: Request,
                   username=Depends(require_admin_review)):
        basic_admin(request, username)
        try:
            with sharing._lock:
                sharing.save_policy(**body.model_dump())
                return snapshot()
        except PolicyConflict:
            raise HTTPException(409, "Sharing policy changed; reload before saving") from None
        except ValueError:
            raise HTTPException(400, "Invalid sharing policy: registered projects and source opt-ins required") from None
        except Exception:
            raise HTTPException(500, "Sharing policy could not be saved") from None

    @router.post("/api/bugfix-search")
    def search(body: BugfixSearchRequest,
               project: str = Query(..., min_length=1, max_length=200),
               _user=Depends(require_auth)):
        if not project.strip() or not body.query.strip():
            raise HTTPException(422, "Explicit project and nonempty query required")
        try:
            result = sharing.search(project, body.query, top_k=body.top_k,
                                    local_only=body.local_only)
            return {"results": list(result.results),
                    "errors": [asdict(error) for error in result.errors],
                    "warnings": list(result.warnings)}
        except LocalSearchError:
            raise HTTPException(503, "Local bugfix search failed") from None
        except ValueError:
            raise HTTPException(400, "Invalid bugfix search project or parameters") from None
        except Exception:
            raise HTTPException(500, "Bugfix search failed") from None

    return router
