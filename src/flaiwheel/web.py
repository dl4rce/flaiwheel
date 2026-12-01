# Flaiwheel – Self-improving knowledge base for AI coding agents
# Copyright (c) 2026 4rce.com Digital Technologies GmbH.
# Use of this software is governed by the Business Source License 1.1. See LICENSE.

"""
Web-UI Backend (FastAPI) – configuration, monitoring, test search.
Runs in a background thread alongside the MCP server.

All per-project endpoints accept an optional ?project=name query parameter.
When omitted the default (first) project is used.
"""
import hashlib
import hmac
import re
import threading
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, StrictBool

from .bugfix_sharing import LocalSearchError
from .sharing_api import create_sharing_router
from .auth import AuthManager
from .connection import bearer_matches, connection_info, load_token
from .bootstrap import KnowledgeBootstrap
from .config import LOCAL_MODELS, RERANKER_MODELS, Config
from .health import PUSH_FAILURE_THRESHOLD, ZombieMonitor
from .knowledge_api import create_knowledge_router
from .facts_api import create_facts_router
from .impact_api import create_impact_router
from .telemetry import TelemetryStore
from .git_auth import GitProvider
from .project import ProjectConfig, ProjectContext, ProjectRegistry, merge_config


class GlobalConfigUpdate(BaseModel):
    embedding_provider: Optional[str] = None
    embedding_model: Optional[str] = None
    openai_api_key: Optional[str] = None
    openai_embedding_model: Optional[str] = None
    chunk_strategy: Optional[str] = None
    chunk_max_chars: Optional[int] = None
    chunk_overlap: Optional[int] = None
    reranker_enabled: Optional[bool] = None
    reranker_model: Optional[str] = None
    rrf_k: Optional[int] = None
    rrf_vector_weight: Optional[float] = None
    rrf_bm25_weight: Optional[float] = None
    min_relevance: Optional[float] = None
    gitleaks_mode: Optional[Literal["block", "warn", "off"]] = None


class ProjectConfigUpdate(BaseModel):
    git_repo_url: Optional[str] = None
    git_branch: Optional[str] = None
    git_sync_interval: Optional[int] = None
    git_docs_subpath: Optional[str] = None
    git_token: Optional[str] = None
    git_provider: Optional[GitProvider] = None
    git_username: Optional[str] = None
    git_auto_push: Optional[bool] = None
    display_name: Optional[str] = None


class AddProjectRequest(BaseModel):
    name: str
    display_name: str = ""
    git_repo_url: str = ""
    git_branch: str = "main"
    git_token: str = ""
    git_provider: GitProvider = "auto"
    git_username: str = ""
    git_docs_subpath: str = ""
    git_auto_push: bool = True
    git_sync_interval: int = 300


class SearchRequest(BaseModel):
    query: str
    top_k: int = 5
    type_filter: Optional[str] = None
    historical: bool = False
    local_only: StrictBool = False


class PasswordChange(BaseModel):
    old_password: str
    new_password: str


class BootstrapExecuteRequest(BaseModel):
    actions: list[str]


class CaptureCommitRequest(BaseModel):
    commit_hash: str
    commit_type: str       # fix, feat, refactor, docs, perf
    commit_message: str
    commit_scope: str = ""
    files_changed: list[str] = []
    diff_summary: str = ""


class CIGuardrailReportRequest(BaseModel):
    violations_found: int = 0
    violations_blocking: int = 0
    violations_fixed_before_merge: int = 0
    cycle_time_baseline_minutes: Optional[float] = None
    cycle_time_actual_minutes: Optional[float] = None
    project: Optional[str] = None
    pr_number: Optional[int] = None
    branch: Optional[str] = None
    commit_sha: Optional[str] = None
    source: str = "github-actions"


def create_web_app(
    global_config: Config,
    registry: ProjectRegistry,
    config_lock: threading.Lock,
    auth: AuthManager,
    get_telemetry: callable = None,
    get_impact_metrics: callable = None,
    record_ci_guardrail: callable = None,
    reset_telemetry: callable = None,
    impact_store: TelemetryStore | None = None,
) -> FastAPI:
    """Factory: returns a FastAPI app backed by a ProjectRegistry."""

    app = FastAPI(
        title="Flaiwheel",
        description="Self-improving knowledge base for AI coding agents",
    )
    security = HTTPBasic(auto_error=False)
    zombie_monitor = ZombieMonitor()

    def require_auth(
        request: Request,
        credentials: Optional[HTTPBasicCredentials] = Depends(security),
    ):
        # Requests from localhost are trusted without credentials.
        # This allows the post-commit git hook to call the API without
        # storing or reading any password — git CLI auth is sufficient context.
        client_host = request.client.host if request.client else ""
        if global_config.connection_mode != "remote" and client_host in ("127.0.0.1", "::1", "localhost"):
            return "localhost"
        # Host loopback publication, not Docker's gateway peer address, protects local mode.
        if global_config.connection_mode == "local":
            return "local"
        if global_config.mcp_auth_required and bearer_matches(
            request.headers.get("authorization", ""), load_token(global_config)
        ):
            return "bearer"

        if credentials is None or not auth.verify(credentials.username, credentials.password):
            raise HTTPException(
                status_code=401,
                detail="Invalid credentials",
                headers={"WWW-Authenticate": 'Basic realm="Flaiwheel"'},
            )
        return credentials.username

    def require_admin_review(
        credentials: Optional[HTTPBasicCredentials] = Depends(security),
    ) -> str:
        # Human confirmation always requires admin credentials, even on loopback.
        if credentials is None or not auth.verify(credentials.username, credentials.password):
            raise HTTPException(
                status_code=401,
                detail="Administrator credentials required",
                headers={"WWW-Authenticate": 'Basic realm="Flaiwheel"'},
            )
        return credentials.username

    app.include_router(create_knowledge_router(registry, require_admin_review, require_auth))
    app.include_router(create_facts_router(registry, require_auth))
    if impact_store is not None:
        app.include_router(create_impact_router(
            impact_store, require_auth, require_admin_review,
            project_exists=lambda name: registry.get(name) is not None,
        ))
    app.include_router(create_sharing_router(
        registry, registry.bugfix_sharing, require_admin_review, require_auth
    ))

    def _resolve(project: str | None) -> ProjectContext:
        ctx = registry.resolve(project)
        if ctx is None:
            names = registry.names()
            if not names:
                raise HTTPException(404, "No projects registered")
            raise HTTPException(404, f"Project not found. Available: {', '.join(names)}")
        return ctx

    # ── Health (no auth — Docker healthcheck) ─────────

    @app.get("/health")
    async def health_check(project: Optional[str] = Query(None)):
        from . import __version__

        zombie_count = zombie_monitor.count()
        if global_config.connection_mode == "remote":
            return {"status": "ok", "version": __version__, "zombie_count": zombie_count}
        if project:
            ctx = registry.resolve(project)
            if not ctx:
                return {"status": "error", "message": f"Project '{project}' not found", "zombie_count": zombie_count}
            status = ctx.health.status
            return {
                "status": "ok" if ctx.health.is_healthy else "degraded",
                "version": __version__,
                "zombie_count": zombie_count,
                "project": ctx.name,
                "chunks": ctx.indexer.collection.count(),
                "last_index_at": status.get("last_index_at"),
                "last_index_ok": status.get("last_index_ok"),
                "last_pull_at": status.get("last_pull_at"),
                "last_pull_ok": status.get("last_pull_ok"),
                "last_push_ok": status.get("last_push_ok"),
                "last_push_error": status.get("last_push_error"),
                "push_failures_consecutive": status.get("push_failures_consecutive", 0),
                "sync_status": "error" if status.get("push_failures_consecutive", 0) >= PUSH_FAILURE_THRESHOLD else "ok",
                "next_push_retry_at": status.get("next_push_retry_at"),
                "divergence_status": status.get("divergence_status"),
                "commits_ahead": status.get("commits_ahead", 0),
                "commits_behind": status.get("commits_behind", 0),
                "last_divergence_at": status.get("last_divergence_at"),
                "git_commit": status.get("git_commit"),
                "git_branch": status.get("git_branch"),
                "searches_total": status.get("searches_total", 0),
                "searches_hits": status.get("searches_hits", 0),
                "searches_misses": status.get("searches_misses", 0),
                "quality_score": status.get("quality_score"),
                "quality_issues_critical": status.get("quality_issues_critical", 0),
                "skipped_files_count": len(status.get("skipped_files", [])),
                "migration_status": status.get("migration_status"),
            }

        # Name the unhealthy projects. Reporting only the default project's
        # numbers while the aggregate says "degraded" leaves no way to tell
        # WHICH repo is failing.
        degraded = [ctx.name for ctx in registry.all() if not ctx.health.is_healthy]
        all_healthy = not degraded

        default = registry.get_default()
        if default:
            status = default.health.status
            return {
                "status": "ok" if all_healthy else "degraded",
                "version": __version__,
                "zombie_count": zombie_count,
                "project": default.name,
                "project_count": len(registry),
                "chunks": default.indexer.collection.count(),
                "last_index_at": status.get("last_index_at"),
                "last_index_ok": status.get("last_index_ok"),
                "last_pull_at": status.get("last_pull_at"),
                "last_pull_ok": status.get("last_pull_ok"),
                "last_push_ok": status.get("last_push_ok"),
                "last_push_error": status.get("last_push_error"),
                "push_failures_consecutive": status.get("push_failures_consecutive", 0),
                "sync_status": "error" if status.get("push_failures_consecutive", 0) >= PUSH_FAILURE_THRESHOLD else "ok",
                "next_push_retry_at": status.get("next_push_retry_at"),
                "divergence_status": status.get("divergence_status"),
                "commits_ahead": status.get("commits_ahead", 0),
                "commits_behind": status.get("commits_behind", 0),
                "last_divergence_at": status.get("last_divergence_at"),
                "degraded_projects": degraded,
                "git_commit": status.get("git_commit"),
                "git_branch": status.get("git_branch"),
                "searches_total": status.get("searches_total", 0),
                "searches_hits": status.get("searches_hits", 0),
                "searches_misses": status.get("searches_misses", 0),
                "quality_score": status.get("quality_score"),
                "quality_issues_critical": status.get("quality_issues_critical", 0),
                "skipped_files_count": len(status.get("skipped_files", [])),
                "migration_status": status.get("migration_status"),
            }

        from . import __version__ as v
        return {"status": "ok", "version": v, "zombie_count": zombie_count, "project_count": 0}

    @app.get("/api/health")
    async def health_detail(
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        ctx = _resolve(project)
        return ctx.health.status

    # ── Web Frontend ──────────────────────────────────

    @app.get("/", response_class=HTMLResponse)
    async def web_frontend(_user: str = Depends(require_auth)):
        template_path = Path(__file__).parent / "templates" / "index.html"
        if template_path.exists():
            panel_path = template_path.parent / "knowledge-panel.html"
            html = template_path.read_text(encoding="utf-8").replace(
                "<!-- KNOWLEDGE_PANEL -->", panel_path.read_text(encoding="utf-8")
            )
            html = html.replace(
                "<!-- SHARING_PANEL -->",
                (template_path.parent / "sharing-panel.html").read_text(encoding="utf-8"),
            )
            html = html.replace(
                "<!-- FACTS_PANEL -->",
                (template_path.parent / "facts-panel.html").read_text(encoding="utf-8"),
            )
            html = html.replace(
                "<!-- IMPACT_PANEL -->",
                (template_path.parent / "impact-panel.html").read_text(encoding="utf-8"),
            )
            return HTMLResponse(html)
        return HTMLResponse("<h1>Template not found</h1>", status_code=500)

    @app.get("/knowledge-panel.js")
    async def knowledge_panel_script(_user: str = Depends(require_auth)):
        script = Path(__file__).parent / "templates" / "knowledge-panel.js"
        return Response(script.read_text(encoding="utf-8"), media_type="application/javascript")

    @app.get("/sharing-panel.js")
    async def sharing_panel_script(_user: str = Depends(require_auth)):
        script = Path(__file__).parent / "templates" / "sharing-panel.js"
        return Response(script.read_text(encoding="utf-8"), media_type="application/javascript")

    @app.get("/facts-panel.js")
    async def facts_panel_script(_user: str = Depends(require_auth)):
        script = Path(__file__).parent / "templates" / "facts-panel.js"
        return Response(script.read_text(encoding="utf-8"), media_type="application/javascript")

    @app.get("/impact-panel.js")
    async def impact_panel_script(_user: str = Depends(require_auth)):
        script = Path(__file__).parent / "templates" / "impact-panel.js"
        return Response(script.read_text(encoding="utf-8"), media_type="application/javascript")

    @app.get("/brand.css")
    async def brand_stylesheet(_user: str = Depends(require_auth)):
        stylesheet = Path(__file__).parent / "templates" / "brand.css"
        return Response(stylesheet.read_text(encoding="utf-8"), media_type="text/css")

    @app.get("/api/connection")
    async def get_connection(request: Request, _user: str = Depends(require_auth)):
        # Legacy deployments may predate canonical external URLs. Use the actual
        # request hostname for display only, never proxy headers or an auth decision.
        return connection_info(global_config, hostname=request.url.hostname or "localhost")

    @app.get("/api/connection/ca.pem")
    async def download_ca(_user: str = Depends(require_auth)):
        info = connection_info(global_config)
        if not info["ca_download"]:
            raise HTTPException(404, "No generated public CA")
        # Fixed public filename only; never serve a caller-selected TLS path.
        return Response((global_config.sse_tls_dir_resolved / "ca.pem").read_bytes(),
                        media_type="application/x-pem-file",
                        headers={"Content-Disposition": 'attachment; filename="flaiwheel-ca.pem"'})

    # ── Project CRUD ──────────────────────────────────

    @app.get("/api/projects")
    async def list_projects(_user: str = Depends(require_auth)):
        projects = []
        for ctx in registry.all():
            stats = ctx.indexer.stats
            h = ctx.health.status
            projects.append({
                "name": ctx.name,
                "display_name": ctx.project_config.display_name,
                "chunks": stats["total_chunks"],
                "quality_score": h.get("quality_score"),
                "git_repo_url": ctx.merged_config.git_repo_url,
                "docs_path": ctx.merged_config.docs_path,
                "config": ctx.project_config.to_safe_dict(),
            })
        return {"projects": projects, "count": len(projects)}

    @app.post("/api/projects")
    async def add_project(
        req: AddProjectRequest,
        _user: str = Depends(require_auth),
    ):
        pc = ProjectConfig(
            name=req.name,
            display_name=req.display_name or req.name,
            git_repo_url=req.git_repo_url,
            git_branch=req.git_branch,
            git_token=req.git_token,
            git_provider=req.git_provider,
            git_username=req.git_username,
            git_docs_subpath=req.git_docs_subpath,
            git_auto_push=req.git_auto_push,
            git_sync_interval=req.git_sync_interval,
        )
        try:
            ctx = registry.setup_new_project(pc)
        except ValueError as e:
            raise HTTPException(409, str(e))
        except Exception as e:
            raise HTTPException(500, f"Failed to add project: {e}")

        return {
            "status": "success",
            "project": ctx.name,
            "chunks": ctx.indexer.stats["total_chunks"],
        }

    @app.delete("/api/projects/{name}")
    async def remove_project(name: str, _user: str = Depends(require_auth)):
        try:
            if not registry.remove(name):
                raise HTTPException(404, f"Project '{name}' not found")
            registry.save()
        except OSError:
            raise HTTPException(503, "Project removal could not be persisted; retry later") from None
        return {"status": "success", "message": f"Project '{name}' removed"}

    # ── Global Config ─────────────────────────────────

    @app.get("/api/config")
    async def get_config(
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        base = global_config.to_safe_dict()
        if project:
            ctx = _resolve(project)
            base["project"] = ctx.project_config.to_safe_dict()
        return {
            "config": base,
            "available_models": LOCAL_MODELS,
            "reranker_models": RERANKER_MODELS,
        }

    @app.post("/api/config")
    async def update_global_config_endpoint(
        update: GlobalConfigUpdate,
        _user: str = Depends(require_auth),
    ):
        with config_lock:
            old_model = global_config.embedding_model
            old_provider = global_config.embedding_provider

            update_dict = update.model_dump(exclude_none=True)
            for key, value in update_dict.items():
                if hasattr(global_config, key):
                    setattr(global_config, key, value)

            global_config.save()
            registry.update_global_config(global_config)

            model_changed = (
                old_model != global_config.embedding_model
                or old_provider != global_config.embedding_provider
            )

        if model_changed:
            from chromadb.utils import embedding_functions as ef_mod
            if global_config.embedding_provider == "local":
                new_ef = ef_mod.SentenceTransformerEmbeddingFunction(
                    model_name=global_config.embedding_model
                )
            else:
                new_ef = ef_mod.OpenAIEmbeddingFunction(
                    api_key=global_config.openai_api_key,
                    model_name=global_config.openai_embedding_model,
                )
            registry.embedding_fn = new_ef

            migrations = []
            for ctx in registry.all():
                result = ctx.indexer.start_model_swap(
                    ctx.merged_config, ctx.index_lock,
                    quality_checker=ctx.quality_checker,
                    health=ctx.health,
                    new_ef=new_ef,
                )
                migrations.append({"project": ctx.name, **result})

            return {
                "status": "success",
                "message": "Config saved — model migration started for all projects",
                "model_changed": True,
                "migrations": migrations,
            }

        return {"status": "success", "message": "Config saved", "model_changed": False}

    # ── Per-project Config ────────────────────────────

    @app.post("/api/projects/{name}/config")
    async def update_project_config(
        name: str,
        update: ProjectConfigUpdate,
        _user: str = Depends(require_auth),
    ):
        ctx = _resolve(name)
        update_dict = update.model_dump(exclude_none=True)
        for key, value in update_dict.items():
            if hasattr(ctx.project_config, key):
                setattr(ctx.project_config, key, value)

        ctx.merged_config = merge_config(global_config, ctx.project_config)
        ctx.indexer.config = ctx.merged_config
        ctx.watcher.config = ctx.merged_config
        registry.save()

        return {"status": "success", "message": f"Project '{name}' config saved"}

    # ── Migration ─────────────────────────────────────

    @app.get("/api/migration/status")
    async def migration_status(
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        ctx = _resolve(project)
        return {"migration": ctx.indexer.migration_status}

    @app.post("/api/migration/cancel")
    async def cancel_migration(
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        ctx = _resolve(project)
        result = ctx.indexer.cancel_migration()
        if result["status"] == "error":
            raise HTTPException(status_code=400, detail=result["message"])
        return result

    # ── Stats / Index ─────────────────────────────────

    @app.get("/api/stats")
    async def get_stats(
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        ctx = _resolve(project)
        return ctx.indexer.stats

    @app.get("/api/telemetry")
    async def telemetry_data(
        _user: str = Depends(require_auth),
    ):
        if get_telemetry:
            return get_telemetry()
        return {}

    @app.get("/api/impact-metrics")
    async def impact_metrics(
        days: int = Query(30, ge=1, le=365),
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        if get_impact_metrics:
            return get_impact_metrics(project=project, days=days)
        return TelemetryStore.empty_impact_metrics(project, days)


    @app.post("/api/telemetry/reset")
    async def reset_telemetry_endpoint(
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        """Zero a single project's summary counters.

        Events (events.jsonl) are preserved so historical impact metrics
        remain reproducible after the reset.
        """
        if reset_telemetry is None:
            raise HTTPException(status_code=503, detail="Telemetry reset unavailable")
        effective = project
        if not effective:
            default_ctx = registry.get_default()
            if default_ctx:
                effective = default_ctx.name
        if not effective:
            raise HTTPException(status_code=400, detail="No project to reset")
        # Make sure the project actually exists before we touch storage.
        if registry.get(effective) is None:
            raise HTTPException(status_code=404, detail=f"Unknown project '{effective}'")
        return reset_telemetry(effective)

    @app.post("/api/telemetry/ci-guardrail-report")
    async def ci_guardrail_report(
        req: CIGuardrailReportRequest,
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        if not record_ci_guardrail:
            raise HTTPException(status_code=503, detail="CI telemetry reporter unavailable")

        effective_project = project or req.project
        if not effective_project:
            default_ctx = registry.get_default()
            if default_ctx:
                effective_project = default_ctx.name

        metadata = {
            "source": req.source,
            "pr_number": req.pr_number,
            "branch": req.branch,
            "commit_sha": req.commit_sha,
        }
        result = record_ci_guardrail(
            project=effective_project,
            violations_found=max(0, int(req.violations_found)),
            violations_blocking=max(0, int(req.violations_blocking)),
            violations_fixed_before_merge=max(0, int(req.violations_fixed_before_merge)),
            cycle_time_baseline_minutes=req.cycle_time_baseline_minutes,
            cycle_time_actual_minutes=req.cycle_time_actual_minutes,
            metadata=metadata,
        )
        if get_impact_metrics:
            result["impact_30d"] = get_impact_metrics(project=effective_project, days=30)
        return result

    @app.post("/api/index-flaiwheel-docs")
    async def index_flaiwheel_docs(
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        ctx = _resolve(project)
        docs_path = Path(ctx.merged_config.docs_path)
        total: int = 0
        files: list[str] = []
        for name in ("README.md", "FLAIWHEEL_TOOLS.md"):
            filepath = docs_path / name
            if filepath.exists():
                try:
                    content = filepath.read_text(encoding="utf-8", errors="ignore")
                    with ctx.index_lock:
                        n = ctx.indexer.index_single(name, content)
                    total += n
                    files.append(name)
                except Exception as e:
                    return {"status": "error", "message": str(e), "file": name}
        return {"status": "success", "chunks": total, "files": files}

    @app.post("/api/reindex")
    async def trigger_reindex(
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        ctx = _resolve(project)
        with ctx.index_lock:
            result = ctx.indexer.index_all(quality_checker=ctx.quality_checker)
        ctx.health.record_index(
            ok=result.get("status") == "success",
            chunks=result.get("chunks_upserted", 0),
            files=result.get("files_indexed", 0),
        )
        ctx.health.record_skipped_files(result.get("quality_skipped", []))
        try:
            qr = ctx.quality_checker.check_all()
            ctx.health.record_quality(
                qr["score"], qr.get("critical", 0),
                qr.get("warnings", 0), qr.get("info", 0),
            )
        except Exception:
            pass
        return result

    @app.post("/api/clear")
    async def clear_index(
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        ctx = _resolve(project)
        with ctx.index_lock:
            ctx.indexer.clear_index()
        return {"status": "success", "message": f"Index cleared for project '{ctx.name}'"}

    @app.post("/api/search")
    async def test_search(
        req: SearchRequest,
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        ctx = _resolve(project)
        if req.type_filter == "bugfix":
            if req.historical and not req.local_only:
                raise HTTPException(400, "Historical bugfix search requires explicit local_only=true")
            if not req.historical:
                try:
                    result = registry.bugfix_sharing.search(
                        ctx.name, req.query, top_k=req.top_k, local_only=req.local_only,
                    )
                except LocalSearchError:
                    raise HTTPException(503, "Local bugfix search failed") from None
                except ValueError:
                    raise HTTPException(400, "Invalid bugfix search project or parameters") from None
                except Exception:
                    raise HTTPException(500, "Bugfix search failed") from None
                return {"query": req.query, "count": len(result.results),
                        "results": list(result.results),
                        "errors": [asdict(error) for error in result.errors],
                        "warnings": list(result.warnings)}
        search_options = {"historical": True} if req.historical else {}
        results = ctx.indexer.search(
            query=req.query, top_k=req.top_k, type_filter=req.type_filter,
            **search_options,
        )
        if req.type_filter == "bugfix":
            results = [dict(hit, source_project=ctx.name, sharing="local") for hit in results]
            return {"query": req.query, "count": len(results), "results": results,
                    "errors": [], "warnings": []}
        return {"query": req.query, "count": len(results), "results": results}

    @app.get("/api/models")
    async def get_models(_user: str = Depends(require_auth)):
        return {
            "local_models": LOCAL_MODELS,
            "reranker_models": RERANKER_MODELS,
            "current": {
                "provider": global_config.embedding_provider,
                "model": (
                    global_config.embedding_model
                    if global_config.embedding_provider == "local"
                    else global_config.openai_embedding_model
                ),
                "reranker_enabled": global_config.reranker_enabled,
                "reranker_model": global_config.reranker_model,
            },
        }

    @app.post("/api/git/pull")
    async def trigger_git_pull(
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        ctx = _resolve(project)
        if not ctx.merged_config.git_repo_url:
            return {"status": "error", "message": "No git repo configured for this project"}

        changed = ctx.watcher.pull_and_check()
        result = None
        if changed:
            with ctx.index_lock:
                result = ctx.indexer.index_all(quality_checker=ctx.quality_checker)
            ctx.health.record_index(
                ok=result.get("status") == "success",
                chunks=result.get("chunks_upserted", 0),
                files=result.get("files_indexed", 0),
            )
            ctx.health.record_skipped_files(result.get("quality_skipped", []))
            try:
                qr = ctx.quality_checker.check_all()
                ctx.health.record_quality(
                    qr["score"], qr.get("critical", 0),
                    qr.get("warnings", 0), qr.get("info", 0),
                )
            except Exception:
                pass

        return {
            "status": "success",
            "changes_detected": changed,
            "reindex_result": result,
        }

    @app.post("/api/auth/change-password")
    async def change_password(
        req: PasswordChange, _user: str = Depends(require_auth),
    ):
        with config_lock:
            ok = auth.change_password(req.old_password, req.new_password)
        if not ok:
            raise HTTPException(status_code=400, detail="Old password is incorrect")
        return {"status": "success", "message": "Password changed"}

    @app.get("/api/quality")
    async def get_quality(
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        ctx = _resolve(project)
        return ctx.quality_checker.check_all()

    # ── Bootstrap / Cleanup ─────────────────────────────

    _bootstrap_cache: dict[str, KnowledgeBootstrap] = {}

    @app.post("/api/bootstrap/analyze")
    async def bootstrap_analyze(
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        ctx = _resolve(project)
        docs = Path(ctx.merged_config.docs_path)
        bootstrap = KnowledgeBootstrap(
            docs_path=docs,
            embedding_fn=registry.embedding_fn,
            quality_checker=ctx.quality_checker,
        )
        report = bootstrap.analyze()
        _bootstrap_cache[ctx.name] = bootstrap
        return report

    @app.get("/api/bootstrap/report")
    async def bootstrap_report(
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        ctx = _resolve(project)
        bootstrap = _bootstrap_cache.get(ctx.name)
        if bootstrap and bootstrap.last_report:
            return bootstrap.last_report
        return {"summary": {"total_files": 0}, "file_inventory": [],
                "duplicate_clusters": [], "proposed_actions": [],
                "needs_ai_rewrite": []}

    @app.post("/api/bootstrap/execute")
    async def bootstrap_execute(
        req: BootstrapExecuteRequest,
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        ctx = _resolve(project)
        bootstrap = _bootstrap_cache.get(ctx.name)
        if not bootstrap or not bootstrap.last_report:
            raise HTTPException(400, "No analysis report. Run analyze first.")
        result = bootstrap.execute(req.actions)
        if result.get("executed", 0) > 0:
            with ctx.index_lock:
                ctx.indexer.index_all(quality_checker=ctx.quality_checker)
            result["push"] = ctx.watcher.push_pending()
        return result

    # ── GitHub Webhook (HMAC auth) ────────────────────

    @app.get("/api/search/by-file")
    async def search_by_file(
        filename: str = Query(..., description="File path or name, e.g. payment.service.ts"),
        top_k: int = Query(4, ge=1, le=10),
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        """Return Flaiwheel knowledge relevant to a specific source file.

        Used by IDE extensions (VS Code, Cursor), Claude Code hooks, and any tool
        that wants to pre-load context for a file without a manual search query.
        Trusted from localhost without credentials.

        Returns a lightweight JSON payload optimised for IDE consumption.
        """
        ctx = _resolve(project)

        # Derive search query from filename (mirrors get_file_context MCP tool logic)
        from pathlib import Path as _Path
        p = _Path(filename)
        _skip = {"src", "lib", "app", "components", "utils", "helpers", "common", "shared", ".", ""}
        stem = re.sub(r"\.", " ", p.stem)
        parent = p.parent.name if p.parent.name not in _skip else ""
        query = f"{stem} {parent}".strip()

        results = ctx.indexer.search(query=query, top_k=top_k)

        return {
            "filename": filename,
            "query": query,
            "project": ctx.name,
            "count": len(results),
            "results": [
                {
                    "title": r.get("heading") or r["source"],
                    "source": r["source"],
                    "type": r.get("type", "—"),
                    "relevance": r.get("relevance", 0),
                    "summary": r.get("text", "")[:300],
                }
                for r in results
            ],
        }

    @app.post("/api/capture-commit")
    async def capture_commit(
        req: CaptureCommitRequest,
        project: Optional[str] = Query(None),
        _user: str = Depends(require_auth),
    ):
        """Capture a git commit as a structured knowledge doc.

        Called automatically by the Flaiwheel post-commit git hook.
        Generates a markdown file from the commit data, indexes it, and pushes it
        to the knowledge repo — no agent or MCP session required.

        Supported commit types (Conventional Commits):
          fix      → bugfix-log/
          feat     → changelog/
          refactor → best-practices/
          docs     → architecture/
          perf     → best-practices/
        """
        ctx = _resolve(project)
        today = date.today().isoformat()
        slug = re.sub(r"[^a-z0-9]+", "-", req.commit_message.lower()).strip("-")[:60]
        files_str = ", ".join(req.files_changed) if req.files_changed else "—"
        scope_str = f" ({req.commit_scope})" if req.commit_scope else ""
        short_hash = req.commit_hash[:8] if req.commit_hash else "unknown"

        commit_type = req.commit_type.lower()

        if commit_type == "fix":
            filename = f"bugfix-log/{today}-{slug}.md"
            content = (
                f"# {req.commit_message}\n\n"
                f"**Date:** {today}  \n"
                f"**Commit:** `{short_hash}`  \n"
                f"**Scope:** {req.commit_scope or '—'}  \n"
                f"**Affected files:** {files_str}\n\n"
                f"## Root Cause\n"
                f"*Auto-captured from git commit — enrich with root cause details.*\n\n"
                f"## Solution\n"
                f"{req.diff_summary or f'See commit `{short_hash}` for full diff.'}\n\n"
                f"## Lesson Learned\n"
                f"*Review and enrich this entry with lessons learned and prevention tips.*\n"
            )
        elif commit_type == "feat":
            filename = f"changelog/{today}-{slug}.md"
            content = (
                f"# {req.commit_message}\n\n"
                f"**Date:** {today}  \n"
                f"**Commit:** `{short_hash}`  \n"
                f"**Scope:** {req.commit_scope or '—'}  \n"
                f"**Changed files:** {files_str}\n\n"
                f"## Summary\n"
                f"*Auto-captured from git commit — enrich with feature description.*\n\n"
                f"## Changes\n"
                f"{req.diff_summary or f'See commit `{short_hash}` for full diff.'}\n\n"
                f"## Impact\n"
                f"*Describe user-facing or API-level impact.*\n"
            )
        elif commit_type in ("refactor", "perf"):
            filename = f"best-practices/{today}-{slug}.md"
            content = (
                f"# {req.commit_message}\n\n"
                f"**Date:** {today}  \n"
                f"**Commit:** `{short_hash}`  \n"
                f"**Type:** {commit_type}{scope_str}  \n"
                f"**Affected files:** {files_str}\n\n"
                f"## What Changed\n"
                f"{req.diff_summary or f'See commit `{short_hash}` for full diff.'}\n\n"
                f"## Pattern / Rationale\n"
                f"*Describe the pattern established and why it improves the codebase.*\n\n"
                f"## When to Apply\n"
                f"*Describe when this pattern should be reused.*\n"
            )
        elif commit_type == "docs":
            filename = f"architecture/{today}-{slug}.md"
            content = (
                f"# {req.commit_message}\n\n"
                f"**Date:** {today}  \n"
                f"**Commit:** `{short_hash}`  \n"
                f"**Changed files:** {files_str}\n\n"
                f"## Overview\n"
                f"{req.diff_summary or f'See commit `{short_hash}` for full diff.'}\n\n"
                f"## Decisions\n"
                f"*Enrich with architectural decisions documented in this change.*\n"
            )
        else:
            return {"status": "skipped", "reason": f"commit type '{commit_type}' not captured"}

        filepath = Path(ctx.merged_config.docs_path) / filename
        safe_base = Path(ctx.merged_config.docs_path).resolve()
        if not filepath.resolve().is_relative_to(safe_base):
            raise HTTPException(status_code=400, detail="Path traversal detected")

        filepath.parent.mkdir(parents=True, exist_ok=True)
        filepath.write_text(content, encoding="utf-8")
        chunk_count = ctx.indexer.index_single(filename, content)
        push = ctx.watcher.push_pending()

        return {
            "status": "captured",
            "filename": filename,
            "chunks": chunk_count,
            "commit": short_hash,
            "type": commit_type,
            "push": push,
        }

    def require_remote_auth(
        request: Request,
        credentials: Optional[HTTPBasicCredentials] = Depends(security),
    ):
        if global_config.connection_mode == "remote":
            return require_auth(request, credentials)
        return "legacy-webhook"

    @app.post("/webhook/github")
    async def github_webhook(request: Request, _user: str = Depends(require_remote_auth)):
        body = await request.body()

        matched_ctx: ProjectContext | None = None
        for ctx in registry.all():
            secret = ctx.merged_config.webhook_secret
            if secret:
                sig_header = request.headers.get("x-hub-signature-256", "")
                expected = "sha256=" + hmac.new(
                    secret.encode(), body, hashlib.sha256,
                ).hexdigest()
                if hmac.compare_digest(sig_header, expected):
                    matched_ctx = ctx
                    break

        if matched_ctx is None:
            default = registry.get_default()
            if default and not default.merged_config.webhook_secret:
                matched_ctx = default

        if matched_ctx is None:
            raise HTTPException(status_code=403, detail="Invalid signature or no matching project")

        event = request.headers.get("x-github-event", "")
        if event == "ping":
            return {"status": "pong"}

        if event != "push":
            return {"status": "ignored", "event": event}

        changed = matched_ctx.watcher.pull_and_check()
        result = None
        if changed:
            with matched_ctx.index_lock:
                result = matched_ctx.indexer.index_all(quality_checker=matched_ctx.quality_checker)

        return {
            "status": "ok",
            "project": matched_ctx.name,
            "changes_detected": changed,
            "reindex_result": result,
        }

    return app
