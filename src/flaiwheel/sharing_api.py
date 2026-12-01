"""Standalone bugfix-sharing HTTP contract; no Web/MCP registration or tenant ACLs.

GET/PUT /api/bugfix-sharing return the plain UI policy snapshot with revision.
PUT requires expected_revision from that loaded snapshot (stale writes return409),
plus
both explicit Basic credentials and the caller's authenticating admin dependency;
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
            return {"revision": policy.revision, "enabled": policy.enabled, "source_opt_ins": sources,
                    "destinations": destinations, "projects": projects, "warnings": warnings}

    @router.get("/api/bugfix-sharing")
    def get_policy(_user=Depends(require_auth)):
        try:
            return snapshot()
        except Exception:
            raise HTTPException(500, "Sharing policy unavailable") from None

    @router.put("/api/bugfix-sharing")
    def put_policy(body: SharingPolicyRequest, request: Request,
                   username=Depends(require_admin_review)):
        scheme, _, credentials = request.headers.get("authorization", "").partition(" ")
        if (scheme.lower() != "basic" or not credentials.strip()
                or not isinstance(username, str) or not username.strip()
                or username.lower() in {"bearer", "local", "localhost"}):
            raise HTTPException(403, "Authenticated Basic administrator required")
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
