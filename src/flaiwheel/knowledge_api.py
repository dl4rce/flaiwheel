"""Local knowledge lifecycle HTTP boundary; the caller owns authentication.

Register with ``app.include_router(create_knowledge_router(registry,
require_admin_review, require_auth))``. Both dependencies must authenticate;
require_admin_review must additionally authorize an explicit human admin and
return their username, never a bearer/local-mode sentinel or request-body actor.
It must not be exposed as an MCP confirmation capability. Proposals use only
require_auth and cannot confirm or invalidate knowledge.

Every endpoint requires an existing explicit ``project`` query parameter. POST
bodies carry root-relative ``path``; reviews also carry ``expected_revision``,
``expected_review_heads`` (the exact displayed event snapshot), ``decision``,
``reason`` and optional ``replacement``, ``owner``, ``due`` (alias
``review_due_at``). Detail returns normalized plain JSON text bound to revision;
clients must render it as text, not HTML. No shared-source scope is consulted.
Writes persist under the project index lock, then push outside it. A failed push
never rolls back the durable event. Push diagnostics are deliberately generic.

GET /catalog is the task-focused read path: default filter=attention, limit=25
(maximum 100), optional compact-metadata q and snapshot-bound cursor. Counts
cover the whole project, total covers the query/filter, next_cursor is opaque.
Invalid/query-mismatched cursors return 400, changed snapshots return 409.
refresh=true explicitly rebuilds. Catalog metadata is not live review authority;
/document and expected_revision + expected_review_heads remain unchanged.
"""
from __future__ import annotations

from collections import OrderedDict
import threading
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from .knowledge_catalog import InvalidCursor, KnowledgeCatalog, StaleCatalog
from .knowledge_lifecycle import AuthenticatedHuman, KnowledgeLifecycle, RevisionConflict


class _SafeRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def safe_handler(request):
            try:
                return await handler(request)
            except RequestValidationError:
                # Pydantic's default errors include submitted input (possibly secrets).
                return JSONResponse(status_code=422, content={"detail": "Invalid knowledge request"})

        return safe_handler


class ProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    path: str = Field(min_length=1, max_length=4096)
    reason: str = Field(min_length=1, max_length=16000)
    evidence: str = Field(min_length=1, max_length=32000)


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, populate_by_name=True)

    path: str = Field(min_length=1, max_length=4096)
    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_review_heads: list[str] = Field(max_length=10000)
    decision: Literal["verify", "needs_review", "outdated"]
    reason: str = Field(min_length=1, max_length=16000)
    replacement: str | None = Field(default=None, min_length=1, max_length=4096)
    owner: str | None = Field(default=None, min_length=1, max_length=1000)
    review_due_at: str | None = Field(default=None, alias="due", max_length=100)


def _call(operation):
    try:
        return operation()
    except InvalidCursor:
        raise HTTPException(400, "Invalid catalog cursor or query binding") from None
    except StaleCatalog:
        raise HTTPException(409, "Catalog changed; restart from page one") from None
    except RevisionConflict:
        raise HTTPException(409, "Document changed; inspect the current revision") from None
    except FileNotFoundError:
        raise HTTPException(404, "Knowledge document not found") from None
    except (ValueError, TypeError, UnicodeError, NotADirectoryError):
        raise HTTPException(422, "Invalid knowledge request") from None
    except OSError:
        raise HTTPException(422, "Knowledge path unavailable") from None
    except Exception:
        raise HTTPException(500, "Knowledge operation failed") from None


def _push(ctx):
    try:
        result = ctx.watcher.push_pending()
        status = result.get("status") if isinstance(result, dict) else None
        if status not in {"ok", "noop", "disabled", "failed"}:
            status = "failed"
        files = result.get("files", 0) if isinstance(result, dict) else 0
        if type(files) is not int or files < 0:
            files = 0
        return {"status": status, "files": files,
                "error": "Knowledge persisted; Git push failed" if status == "failed" else None}
    except Exception:
        return {"status": "failed", "files": 0,
                "error": "Knowledge persisted; Git push failed"}


def create_knowledge_router(registry, require_admin_review, require_auth):
    """Build an unregistered router using the caller's trusted auth dependencies."""
    router = APIRouter(prefix="/api/knowledge", tags=["knowledge"], route_class=_SafeRoute)
    catalogs = OrderedDict()
    catalogs_lock = threading.Lock()

    def project_catalog(ctx, project):
        root = str(ctx.merged_config.docs_path)
        key = (project, root, id(ctx))
        with catalogs_lock:
            if key not in catalogs:
                catalogs[key] = KnowledgeCatalog(root)
            catalogs.move_to_end(key)
            # Disposable process-local cache, bounded across inactive projects.
            while len(catalogs) > 32:
                catalogs.popitem(last=False)
            return catalogs[key]

    def context(project):
        if not project.strip():
            raise HTTPException(422, "Explicit project required")
        ctx = registry.get(project)
        if ctx is None:
            raise HTTPException(404, "Knowledge project not found")
        return ctx

    def core(ctx):
        return KnowledgeLifecycle(ctx.merged_config.docs_path)

    @router.get("")
    def list_knowledge(project: str = Query(..., min_length=1, max_length=200),
                       _user=Depends(require_auth)):
        ctx = context(project)
        with ctx.index_lock:
            documents = _call(lambda: core(ctx).list_documents(current_only=False))
        return {"project": project, "documents": documents}

    @router.get("/catalog")
    def catalog(project: str = Query(..., min_length=1, max_length=200),
                q: str = Query("", max_length=500),
                filter: Literal["attention", "all", "unverified", "verified", "needs_review",
                                "overdue", "changed", "conflicts", "warnings", "inactive"] = "attention",
                limit: int = Query(25, ge=1, le=100),
                cursor: str | None = Query(None, max_length=4096),
                refresh: bool = False,
                _user=Depends(require_auth)):
        ctx = context(project)
        with ctx.index_lock:
            return _call(lambda: project_catalog(ctx, project).page(
                project=project, q=q, filter=filter, limit=limit, cursor=cursor, refresh=refresh))

    @router.get("/document")
    @router.get("/detail", include_in_schema=False)
    def detail(project: str = Query(..., min_length=1, max_length=200),
               path: str = Query(..., min_length=1, max_length=4096),
               _user=Depends(require_auth)):
        ctx = context(project)
        with ctx.index_lock:
            document = _call(lambda: core(ctx).read_document(path))
        return {"project": project, "document": document}

    @router.get("/history")
    def history(project: str = Query(..., min_length=1, max_length=200),
                path: str = Query(..., min_length=1, max_length=4096),
                _user=Depends(require_auth)):
        ctx = context(project)
        with ctx.index_lock:
            def read_history():
                catalog = core(ctx)
                state = catalog.inspect_document(path)  # History alone allows missing paths.
                return {"path": state["path"], **catalog.history(path)}
            result = _call(read_history)
        return {"project": project, **result}

    @router.post("/proposals", status_code=201)
    def propose(body: ProposalRequest,
                project: str = Query(..., min_length=1, max_length=200),
                _user=Depends(require_auth)):
        ctx = context(project)
        with ctx.index_lock:
            event = _call(lambda: core(ctx).propose_review(body.path, body.reason, body.evidence))
        return {"project": project, "persisted": True, "event": event, "push": _push(ctx)}

    @router.post("/reviews", status_code=201)
    def review(body: ReviewRequest,
               project: str = Query(..., min_length=1, max_length=200),
               username=Depends(require_admin_review)):
        # Authentication and role checks are the injected dependency's responsibility.
        if not isinstance(username, str) or not username.strip():
            raise HTTPException(403, "Authenticated human admin required")
        actor = _call(lambda: AuthenticatedHuman(username))
        ctx = context(project)
        with ctx.index_lock:
            event = _call(lambda: core(ctx).review(
                body.path, body.expected_revision, body.decision, actor, body.reason,
                body.replacement, owner=body.owner, review_due_at=body.review_due_at,
                expected_review_heads=body.expected_review_heads))
        return {"project": project, "persisted": True, "event": event, "push": _push(ctx)}

    return router
