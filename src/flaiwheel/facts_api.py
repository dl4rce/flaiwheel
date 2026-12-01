"""Standalone facts HTTP boundary; registration/authentication belong to the caller.

Every route requires an explicit project. Evidence is an existing project-local
Markdown reference, not fetched evidence or a claim of truth. Creation is always
unverified; human confirmation belongs exclusively to the knowledge API.

GET defaults to lifecycle-current records (including unverified assertions), not
an inferred validity start. historical=true includes inactive records; as_of is
an independent, half-open valid-time filter and excludes unknown starts. Returned
verification is lifecycle-derived, never trusted from the assertion frontmatter.
Optional view=system caps results at 25 assertions for the card UI, with exact
subject/environment filters. It adds last_confirmed_at only from a valid human
verify event for this revision, never from observed/recorded timestamps. Competing
assertions remain separate; this view does not select truth or group by address.
Conflicts require explicit repeated predicate parameters declaring single-valued
cardinality for this query only; omission returns no candidates. Nothing is
invalidated. Impact follows the core's bounded inbound dependency graph.

Creation/indexing hold the project index lock; pushing never does. Persistence
survives indexing/push failures, reported separately without backend diagnostics.
Parent integration must add infrastructure-fact to the indexer's type mapping
and quality policy before enabling this router; a zero chunk count is not success.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from .knowledge_facts import FactStore
from .knowledge_lifecycle import KnowledgeLifecycle


class _SafeRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def safe_handler(request):
            try:
                return await handler(request)
            except RequestValidationError:
                return JSONResponse(status_code=422, content={"detail": "Invalid facts request"})

        return safe_handler


class FactRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    subject: str = Field(min_length=1, max_length=200)
    predicate: str = Field(min_length=1, max_length=200)
    object: str = Field(min_length=1, max_length=4000)
    environment: str = Field(min_length=1, max_length=200)
    observed_at: str | None = Field(default=None, max_length=100)
    valid_from: str | None = Field(default=None, max_length=100)
    valid_to: str | None = Field(default=None, max_length=100)
    source_path: str | None = Field(default=None, min_length=1, max_length=4096)
    source_revision: str | None = Field(default=None, min_length=1, max_length=200)
    depends_on: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(default_factory=list, max_length=100)
    replaces: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(default_factory=list, max_length=100)


def _call(operation):
    try:
        return operation()
    except FileNotFoundError:
        raise HTTPException(404, "Fact document not found") from None
    except (ValueError, TypeError, KeyError, UnicodeError, OSError):
        raise HTTPException(422, "Invalid facts request or unavailable path") from None
    except Exception:
        raise HTTPException(500, "Facts operation failed") from None


def _push(ctx):
    try:
        result = ctx.watcher.push_pending()
        status = result.get("status") if isinstance(result, dict) else None
        if status not in {"ok", "noop", "disabled", "failed"}:
            status = "failed"
        files = result.get("files", 0) if isinstance(result, dict) else 0
        if type(files) is not int or files < 0:
            files = 0
    except Exception:
        status, files = "failed", 0
    return {"status": status, "files": files,
            "error": "Fact persisted; Git push failed" if status == "failed" else None}


def create_facts_router(registry, require_auth):
    """Return an unregistered router; registry.get must not create projects."""
    router = APIRouter(prefix="/api/facts", tags=["facts"], route_class=_SafeRoute)

    def context(project):
        if not project.strip():
            raise HTTPException(422, "Explicit project required")
        ctx = _call(lambda: registry.get(project))
        if ctx is None:
            raise HTTPException(404, "Facts project not found")
        return ctx

    @router.get("")
    def list_facts(project: str = Query(..., min_length=1, max_length=200),
                   historical: bool = False,
                   as_of: str | None = Query(None, max_length=100),
                   environment: str | None = Query(None, min_length=1, max_length=200),
                   subject: str | None = Query(None, min_length=1, max_length=200),
                   view: Literal["system"] | None = None,
                   limit: int = Query(100, ge=1, le=1000),
                   _user=Depends(require_auth)):
        ctx = context(project)

        def read():
            store = FactStore(ctx.merged_config.docs_path)
            lifecycle = KnowledgeLifecycle(ctx.merged_config.docs_path)
            # Validate an instant even when this project has no records.
            if as_of is not None:
                instant = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
                if instant.tzinfo is None or instant.utcoffset() is None:
                    raise ValueError("An aware instant is required")
            cap = min(limit, 25) if view == "system" else limit
            snapshot = lifecycle.review_snapshot()
            results = []
            for fact in store.list_facts(as_of=as_of, environment=environment):
                if subject is not None and fact.subject != subject:
                    continue
                path = f"infrastructure-facts/{fact.id}.md"
                state = lifecycle.inspect_document(path, review_snapshot=snapshot)
                if not historical and not lifecycle.eligible(state):
                    continue
                if len(results) == cap:
                    return {"project": project, "facts": results, "truncated": True}
                record = {**asdict(fact), "path": path,
                          "verification": state["verification"],
                          "lifecycle": state["lifecycle"], "warnings": state["warnings"]}
                if view == "system":
                    confirmations = [event for event in snapshot.by_path.get(path, [])
                                     if event["kind"] == "review" and event["decision"] == "verify"
                                     and event["revision"] == state["revision"]]
                    record["last_confirmed_at"] = None
                    if confirmations and not snapshot.warnings:
                        latest = max(confirmations, key=lambda event: datetime.fromisoformat(
                            event["at"].replace("Z", "+00:00")))
                        record["last_confirmed_at"] = latest["at"]
                results.append(record)
            return {"project": project, "facts": results, "truncated": False}

        with ctx.index_lock:
            return _call(read)

    @router.post("", status_code=201)
    def create_fact(body: FactRequest,
                    project: str = Query(..., min_length=1, max_length=200),
                    _user=Depends(require_auth)):
        ctx = context(project)

        def persist():
            lifecycle = KnowledgeLifecycle(ctx.merged_config.docs_path)
            if body.source_path is not None:
                # Descriptor-based read rejects symlinks, traversal and private paths.
                # The supplied source revision remains an assertion, not attestation.
                lifecycle.read_document(body.source_path)
            values = body.model_dump()
            values["depends_on"] = tuple(body.depends_on)
            values["replaces"] = tuple(body.replaces)
            fact = FactStore(ctx.merged_config.docs_path).create_fact(**values)
            path = f"infrastructure-facts/{fact.id}.md"
            try:
                content = lifecycle.read_document(path)["content"]
                chunks = ctx.indexer.index_single(path, content)
                indexed = type(chunks) is int and chunks > 0
            except Exception:
                chunks, indexed = 0, False
            return {"project": project, "persisted": True, "id": fact.id, "path": path,
                    "verification": "unverified", "indexed": indexed,
                    "chunks": chunks if indexed else 0,
                    "index_error": None if indexed else "Fact persisted; indexing incomplete"}

        with ctx.index_lock:
            result = _call(persist)
        return {**result, "push": _push(ctx)}

    @router.get("/conflicts")
    def conflicts(project: str = Query(..., min_length=1, max_length=200),
                  predicate: list[Annotated[str, Field(min_length=1, max_length=200)]] = Query(default=[], max_length=50),
                  environment: str | None = Query(None, min_length=1, max_length=200),
                  limit: int = Query(100, ge=1, le=1000),
                  _user=Depends(require_auth)):
        ctx = context(project)
        with ctx.index_lock:
            candidates = _call(lambda: FactStore(ctx.merged_config.docs_path).propose_conflicts(
                single_valued_predicates=set(predicate), environment=environment))
        return {"project": project, "conflicts": candidates[:limit],
                "truncated": len(candidates) > limit}

    @router.get("/impact")
    def impact(project: str = Query(..., min_length=1, max_length=200),
               entity: str = Query(..., min_length=1, max_length=200),
               max_depth: int = Query(8, ge=0, le=32),
               max_nodes: int = Query(100, ge=1, le=1000),
               max_documents: int = Query(10000, ge=1, le=10000),
               _user=Depends(require_auth)):
        ctx = context(project)
        with ctx.index_lock:
            result = _call(lambda: FactStore(ctx.merged_config.docs_path).impact(
                entity, max_depth=max_depth, max_nodes=max_nodes, max_documents=max_documents))
        return {"project": project, "entity": entity, "impact": result}

    return router
