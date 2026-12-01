"""Project-local candidate fact tools; no inference, approval, or session mutation.

Integrate with ``register_fact_tools(mcp, resolve_context)`` where the resolver
accepts (project_or_none, mcp_context) and returns (project_context, error_text).
Indexing requires the parent's infrastructure-fact type/quality mapping.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
import json
from typing import Annotated

from mcp.server.fastmcp import Context
from pydantic import Field

from .knowledge_facts import FactStore
from .knowledge_lifecycle import KnowledgeLifecycle


Text = Annotated[str, Field(min_length=1, max_length=200, strict=True)]
Instant = Annotated[str, Field(max_length=100, strict=True)]
TopK = Annotated[int, Field(ge=1, le=1000, strict=True)]
Edges = Annotated[list[Text], Field(max_length=100)]


def _json(value):
    return json.dumps(value, default=lambda item: item.isoformat() if isinstance(item, datetime) else asdict(item))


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


def register_fact_tools(mcp, resolve_context):
    """Register four tools using the server's read-only project resolver contract."""
    def run(project, mcp_ctx, operation, *, push=False):
        try:
            ctx, error = resolve_context(project or None, mcp_ctx)
            if ctx is None:
                return _json({"error": error or "Facts project not found"})
            with ctx.index_lock:
                result = {"project": ctx.name, **operation(ctx)}
            if push:
                result["push"] = _push(ctx)
            return _json(result)
        except FileNotFoundError:
            return _json({"error": "Fact document not found"})
        except (ValueError, TypeError, KeyError, UnicodeError, OSError):
            return _json({"error": "Invalid facts request or unavailable path"})
        except Exception:
            return _json({"error": "Facts operation failed"})

    @mcp.tool()
    def create_knowledge_fact(
        subject: Text, predicate: Text,
        object: Annotated[str, Field(min_length=1, max_length=4000, strict=True)],
        environment: Text,
        observed_at: Instant | None = None, valid_from: Instant | None = None,
        valid_to: Instant | None = None,
        source_path: Annotated[str, Field(min_length=1, max_length=4096, strict=True)] | None = None,
        source_revision: Text | None = None,
        depends_on: Edges | None = None, replaces: Edges | None = None,
        project: str = "", mcp_ctx: Context = None,
    ) -> str:
        """Persist an UNVERIFIED candidate assertion, never established truth.

        Explicit provenance is optional; source_path must reference existing Markdown
        in this project, source_revision is caller-asserted, not attested. No evidence
        is fetched or inferred. Unknown validity stays unknown. Dependencies refer
        only to IDs in this checkout, never other projects. Index under the project
        lock, push outside it; failures report durable local persistence separately.
        No verification or human-review action is available to agents.
        """
        def persist(ctx):
            lifecycle = KnowledgeLifecycle(ctx.merged_config.docs_path)
            if source_path is not None:
                lifecycle.read_document(source_path)
            fact = FactStore(ctx.merged_config.docs_path).create_fact(
                subject=subject, predicate=predicate, object=object, environment=environment,
                observed_at=observed_at, valid_from=valid_from, valid_to=valid_to,
                source_path=source_path, source_revision=source_revision,
                depends_on=tuple(depends_on or ()), replaces=tuple(replaces or ()))
            path = f"infrastructure-facts/{fact.id}.md"
            try:
                content = lifecycle.read_document(path)["content"]
                chunks = ctx.indexer.index_single(path, content)
                indexed = type(chunks) is int and chunks > 0
            except Exception:
                chunks, indexed = 0, False
            return {"persisted": True, "id": fact.id, "path": path,
                    "verification": "unverified", "indexed": indexed,
                    "chunks": chunks if indexed else 0,
                    "index_error": None if indexed else "Fact persisted; indexing incomplete"}
        return run(project, mcp_ctx, persist, push=True)

    @mcp.tool()
    def list_knowledge_facts(
        historical: bool = False, as_of: Instant | None = None,
        environment: Text | None = None, top_k: TopK = 100,
        project: str = "", mcp_ctx: Context = None,
    ) -> str:
        """List candidate assertions, not truth; default is lifecycle-current.

        Current includes unverified assertions. historical includes inactive records.
        as_of independently filters UTC-aware half-open validity [start,end), excluding
        unknown starts; it does not reconstruct past recorded knowledge. Return explicit
        provenance and lifecycle-derived verification, bounded by top_k. Read-only,
        scoped to the resolved project without changing the session project.
        """
        def read(ctx):
            lifecycle = KnowledgeLifecycle(ctx.merged_config.docs_path)
            results = []
            for fact in FactStore(ctx.merged_config.docs_path).list_facts(as_of=as_of, environment=environment):
                path = f"infrastructure-facts/{fact.id}.md"
                state = lifecycle.inspect_document(path)
                if historical or lifecycle.eligible(state):
                    results.append({**asdict(fact), "path": path,
                                    "verification": state["verification"],
                                    "lifecycle": state["lifecycle"], "warnings": state["warnings"]})
            return {"facts": results[:top_k], "truncated": len(results) > top_k}
        return run(project, mcp_ctx, read)

    @mcp.tool()
    def fact_conflicts(
        single_valued_predicates: Annotated[list[Text], Field(max_length=50)] | None = None,
        environment: Text | None = None, top_k: TopK = 100,
        project: str = "", mcp_ctx: Context = None,
    ) -> str:
        """Propose conflicts for explicitly declared single-valued predicates only.

        Omission returns no candidates. Includes historical/unverified assertions;
        candidates are not truth or automatic invalidations. Unknown validity can
        yield possible overlaps. Read-only, project-local, bounded by top_k.
        """
        def read(ctx):
            candidates = FactStore(ctx.merged_config.docs_path).propose_conflicts(
                single_valued_predicates=set(single_valued_predicates or ()), environment=environment)
            return {"conflicts": candidates[:top_k], "truncated": len(candidates) > top_k}
        return run(project, mcp_ctx, read)

    @mcp.tool()
    def fact_impact(
        entity: Text, max_depth: Annotated[int, Field(ge=0, le=32, strict=True)] = 8,
        max_nodes: TopK = 100,
        max_documents: Annotated[int, Field(ge=1, le=10000, strict=True)] = 10000,
        project: str = "", mcp_ctx: Context = None,
    ) -> str:
        """Read bounded candidate impact through explicit inbound depends_on/replaces.

        Scan this project's Markdown only, never cross-project dependencies; no
        inference, approval or mutation. Includes historical/unverified nodes. Seed
        is excluded; truncation is explicit and scan-limit exhaustion is an error.
        """
        return run(project, mcp_ctx, lambda ctx: {
            "entity": entity, "impact": FactStore(ctx.merged_config.docs_path).impact(
                entity, max_depth=max_depth, max_nodes=max_nodes, max_documents=max_documents)})
