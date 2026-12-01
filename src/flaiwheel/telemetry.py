# Flaiwheel – Self-improving knowledge base for AI coding agents
# Copyright (c) 2026 4rce.com Digital Technologies GmbH.
# Use of this software is governed by the Business Source License 1.1. See LICENSE.

"""
Persistent telemetry storage and impact metrics.

Telemetry has two storage tiers:

1. **Hot tier (Docker volume)** — written on every tool call:
     <vectorstore_path>/telemetry/summary.json
     <vectorstore_path>/telemetry/events.jsonl
   Survives container restarts and image updates, but is lost when the
   ``flaiwheel-data`` volume is removed.

2. **Cold-start tier (knowledge repo)** — a *summary* slice is mirrored
   periodically into each project's knowledge repo at
     <project_docs_path>/.flaiwheel/telemetry.json
   This file lives next to the docs and is excluded from indexing
   (see ``indexer._iter_docs`` and ``quality._check_*``).  When the
   Docker volume is wiped, ``hydrate_from_mirrors()`` reconstructs the
   in-memory summary from the per-project mirror files on the next
   start so dashboards do not reset to zero.

Events (``events.jsonl``) are intentionally *not* mirrored — they would
make commit history noisy and they are only used for the rolling
``impact-metrics`` window. Missing assessments remain unknown, not zero savings.
"""

import json
import math
import threading
import time
from uuid import uuid4
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def _monotonic() -> float:
    """Wrap ``time.monotonic`` so tests can patch it deterministically."""
    return time.monotonic()

# Per-project summary mirror file (relative to each project's docs_path).
# Kept under ``.flaiwheel/`` so the indexer / quality checker skip it.
MIRROR_DIRNAME = ".flaiwheel"
MIRROR_FILENAME = "telemetry.json"

# Minimum interval between two mirror writes for the *same* project.
# Hot-tier writes still happen on every call; only the knowledge-repo
# mirror is rate-limited so we don't generate one Git commit per tool call.
MIRROR_MIN_INTERVAL_SECONDS = 60.0


def _project_defaults() -> dict[str, int | str]:
    return {
        "searches": 0,
        "search_misses": 0,
        "bugfix_searches": 0,
        "writes": 0,
        "bugfix_writes": 0,
        "session_saves": 0,
        "total_calls": 0,
        "last_tool": "",
        "nudges_sent": 0,
        "ci_reports": 0,
        "guardrail_violations_found": 0,
        "guardrail_violations_blocking": 0,
        "guardrail_violations_fixed": 0,
    }


# Explicit choices, never defaults or empirical benchmarks.
EFFORT_SCENARIOS = {
    "lookup": (1, 5),
    "context": (5, 20),
    "solution": (15, 60),
    "debug": (30, 120),
}
MAX_EFFORT_MINUTES = 10080  # One week per assessed task.
MAX_DURATION_MINUTES = 525600  # One year per reported task duration.
MAX_FINDINGS = 1000000


class TelemetryStore:

    def __init__(self, vectorstore_path: str):
        root = Path(vectorstore_path) / "telemetry"
        root.mkdir(parents=True, exist_ok=True)
        self._summary_path = root / "summary.json"
        self._events_path = root / "events.jsonl"
        self._lock = threading.Lock()

        # Per-project mirror configuration: name -> docs_path
        # Populated by ``set_project_mirror`` once projects are loaded.
        self._mirror_roots: dict[str, Path] = {}
        # Last successful mirror write per project (monotonic seconds).
        self._mirror_last_write: dict[str, float] = {}

    # ── Cold-start mirror configuration ──────────────

    def set_project_mirror(self, project: str, docs_path: Path | str) -> None:
        """Register the knowledge-repo docs path for a project.

        After this call, ``save_summary`` will (rate-limited) mirror the
        project's slice into ``<docs_path>/.flaiwheel/telemetry.json`` so
        the data survives ``docker volume rm`` of ``flaiwheel-data``.
        """
        if not project:
            return
        with self._lock:
            self._mirror_roots[project] = Path(docs_path)

    def hydrate_from_mirrors(self) -> dict[str, dict]:
        """Reconstruct the in-memory summary from per-project mirror files.

        Called once on startup *after* ``set_project_mirror`` has been
        invoked for every known project. Only fills slices that are
        missing from ``summary.json`` (the Docker-volume file wins when
        both exist) so a corrupted mirror cannot overwrite live data.

        Returns the merged summary so the caller can rebind its
        in-memory cache atomically.
        """
        with self._lock:
            current = self._load_summary_locked()
            mirror_roots = dict(self._mirror_roots)

        recovered = 0
        for project, docs_path in mirror_roots.items():
            if project in current:
                continue
            mirror_path = Path(docs_path) / MIRROR_DIRNAME / MIRROR_FILENAME
            if not mirror_path.exists():
                continue
            try:
                raw = json.loads(mirror_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if not isinstance(raw, dict):
                continue
            # Mirror files store the project's *slice* directly.
            current[project] = self._normalize_project(raw)
            recovered += 1

        if recovered > 0:
            # Persist the hydrated state to the hot tier so subsequent
            # restarts (with the volume intact) don't re-read mirrors.
            self.save_summary(current)
        return current

    def load_summary(self) -> dict[str, dict]:
        with self._lock:
            return self._load_summary_locked()

    def _load_summary_locked(self) -> dict[str, dict]:
        if not self._summary_path.exists():
            return {}
        try:
            raw = json.loads(self._summary_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
        if not isinstance(raw, dict):
            return {}
        normalized: dict[str, dict] = {}
        for project, values in raw.items():
            normalized[project] = self._normalize_project(values)
        return normalized

    def save_summary(self, summary: dict[str, dict]) -> None:
        with self._lock:
            normalized = {
                project: self._normalize_project(values)
                for project, values in summary.items()
            }
            tmp = self._summary_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(normalized, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            tmp.replace(self._summary_path)

            # Mirror each project's slice into its knowledge repo
            # (rate-limited; ignores projects without a registered mirror).
            now = _monotonic()
            for project, slice_data in normalized.items():
                root = self._mirror_roots.get(project)
                if root is None:
                    continue
                last = self._mirror_last_write.get(project, 0.0)
                if (now - last) < MIRROR_MIN_INTERVAL_SECONDS:
                    continue
                if self._write_mirror_locked(project, root, slice_data):
                    self._mirror_last_write[project] = now

    def reset_project(self, project: str) -> dict:
        """Zero a single project's summary counters.

        Clears the in-memory slice (via the next ``save_summary`` call),
        the Docker-volume copy, and the knowledge-repo mirror. Returns
        the freshly zeroed slice. Events (``events.jsonl``) are kept
        intact so historical impact metrics remain reproducible.
        """
        if not project:
            return _project_defaults()

        fresh = _project_defaults()
        with self._lock:
            summary = self._load_summary_locked()
            summary[project] = dict(fresh)
            tmp = self._summary_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(summary, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            tmp.replace(self._summary_path)

            root = self._mirror_roots.get(project)
            if root is not None:
                # Force-write (bypass rate limit) so a remote viewer sees
                # the reset immediately.
                self._write_mirror_locked(project, root, fresh)
                self._mirror_last_write[project] = _monotonic()
        return dict(fresh)

    def _write_mirror_locked(
        self, project: str, root: Path, slice_data: dict
    ) -> bool:
        """Write a single project's mirror file. Lock must be held."""
        try:
            target_dir = root / MIRROR_DIRNAME
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / MIRROR_FILENAME
            tmp = target.with_suffix(".tmp")
            payload = {
                "project": project,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                **slice_data,
            }
            tmp.write_text(
                json.dumps(payload, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            tmp.replace(target)
            return True
        except OSError:
            # Mirror write failures are non-fatal — hot tier already has
            # the data. Try again on the next save.
            return False

    def append_event(self, event_type: str, project: str, payload: dict[str, Any]) -> dict:
        """Append an event with an immutable, server-owned ordering envelope."""
        with self._lock:
            event = {
                **payload,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "event_id": uuid4().hex,
                "event_type": event_type,
                "project": project or "_default",
            }
            with self._events_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(event, sort_keys=True, allow_nan=False) + "\n")
        return event

    @staticmethod
    def _identity(value: Any) -> str:
        if not isinstance(value, str) or not value.strip() or len(value) > 200:
            raise ValueError("Invalid project or task identity")
        if any(ord(c) < 32 for c in value):
            raise ValueError("Invalid project or task identity")
        return value.strip()

    @staticmethod
    def _minutes(value: Any, maximum: float) -> float:
        if type(value) not in (int, float) or not 0 <= value <= maximum or not math.isfinite(value):
            raise ValueError("Invalid minute range")
        return float(value)

    @classmethod
    def _assessment_payload(cls, task_id, assessment, effort_low_minutes=None,
                            effort_high_minutes=None, scenario=None) -> dict:
        task_id = cls._identity(task_id)
        if assessment not in ("useful", "not_useful", "not_assessed"):
            raise ValueError("Invalid assessment")
        if scenario is not None:
            if not isinstance(scenario, str) or scenario not in EFFORT_SCENARIOS:
                raise ValueError("Invalid illustrative scenario")
            if effort_low_minutes is not None or effort_high_minutes is not None:
                raise ValueError("Choose a scenario or an explicit range, not both")
            effort_low_minutes, effort_high_minutes = EFFORT_SCENARIOS[scenario]
        has_range = effort_low_minutes is not None or effort_high_minutes is not None
        if has_range:
            if assessment == "not_assessed":
                raise ValueError("An effort range requires an assessment")
            low = cls._minutes(effort_low_minutes, MAX_EFFORT_MINUTES)
            high = cls._minutes(effort_high_minutes, MAX_EFFORT_MINUTES)
            if low > high:
                raise ValueError("Invalid minute range")
            if assessment == "not_useful" and high != 0:
                raise ValueError("Positive effort avoided requires useful knowledge")
        else:
            low = high = None
        return {"task_id": task_id, "assessment": assessment,
                "effort_low_minutes": low, "effort_high_minutes": high,
                "scenario": scenario}

    def record_task(self, project: str, task_id: str) -> dict:
        """Register a task explicitly; arbitrary reads do not enter coverage."""
        return self.append_event("task_recorded", self._identity(project),
                                 {"task_id": self._identity(task_id)})

    def record_assessment(self, project: str, task_id: str, assessment: str,
                          effort_low_minutes: float | None = None,
                          effort_high_minutes: float | None = None,
                          scenario: str | None = None, *,
                          human_confirmed: bool = False) -> dict:
        """Replace a task's assessment. Human provenance is a trusted caller decision.

        HTTP callers must use the admin-review dependency, never a body field,
        to enable human_confirmed. No free-text prompts or source snippets persist.
        """
        payload = self._assessment_payload(task_id, assessment, effort_low_minutes,
                                           effort_high_minutes, scenario)
        payload["basis"] = "human_confirmed" if human_confirmed else "agent_reported"
        return self.append_event("task_assessment", self._identity(project), payload)

    def record_ci_report(self, project: str, task_id: str | None = None,
                         violations_found: int = 0, violations_blocking: int = 0,
                         violations_fixed_before_merge: int = 0,
                         cycle_time_baseline_minutes: float | None = None,
                         cycle_time_actual_minutes: float | None = None) -> dict:
        payload = {}
        if task_id is not None:
            payload["task_id"] = self._identity(task_id)
        for name, value in (("violations_found", violations_found),
                            ("violations_blocking", violations_blocking),
                            ("violations_fixed_before_merge", violations_fixed_before_merge)):
            if type(value) is not int or not 0 <= value <= MAX_FINDINGS:
                raise ValueError("Invalid finding count")
            payload[name] = value
        for name, value in (("cycle_time_baseline_minutes", cycle_time_baseline_minutes),
                            ("cycle_time_actual_minutes", cycle_time_actual_minutes)):
            if value is not None:
                payload[name] = self._minutes(value, MAX_DURATION_MINUTES)
        return self.append_event("ci_guardrail_report", self._identity(project), payload)

    def compute_impact_metrics(self, project: str | None, days: int = 30) -> dict[str, Any]:
        return self._aggregate_impact(self._iter_events(project), project, days)

    @classmethod
    def empty_impact_metrics(cls, project: str | None = None, days: int = 30) -> dict[str, Any]:
        """The unknown-evidence response for integrations without a telemetry store."""
        return cls._aggregate_impact([], project, days)

    @classmethod
    def _aggregate_impact(cls, events, project, days) -> dict[str, Any]:
        """Report evidence, not ROI. Task cohorts use their first explicit record.

        Corrections are latest-wins as of now, even when appended out of file
        order. They do not move a task into a newer cohort. Legacy unlinked CI
        reports remain report counts; no distinct task or causal claim is inferred.
        """
        if type(days) is not int or not 1 <= days <= 365:
            raise ValueError("Invalid impact window")
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(days=days)
        search_events = search_hits = ci_reports = 0
        tasks: dict[tuple[str, str], datetime] = {}
        assessments: dict[tuple[str, str], tuple] = {}
        linked_reports: dict[tuple[str, str], tuple] = {}
        unlinked_reports = []
        seen_ids = set()
        for position, event in enumerate(events):
            ts = cls._parse_ts(event.get("timestamp"))
            if ts is None or ts > now:
                continue
            event_id = event.get("event_id")
            if isinstance(event_id, str) and event_id:
                identity = (str(event.get("project", "")), event_id)
                if identity in seen_ids:
                    continue
                seen_ids.add(identity)
            else:
                event_id = f"legacy-{position:020d}"
            order = (ts, event_id)
            kind = event.get("event_type")
            if kind == "search_result" and ts >= cutoff:
                search_events += 1
                search_hits += event.get("hit") is True
            if kind == "ci_guardrail_report" and ts >= cutoff:
                ci_reports += 1
            if kind not in ("task_recorded", "task_assessment", "ci_guardrail_report"):
                continue
            try:
                task_id = cls._identity(event.get("task_id"))
                name = cls._identity(event.get("project"))
            except ValueError:
                if kind == "ci_guardrail_report" and ts >= cutoff:
                    unlinked_reports.append(event)
                continue
            key = (name, task_id)
            if kind == "task_assessment":
                try:
                    # Stored scenario ranges have already been expanded by the writer.
                    cls._assessment_payload(task_id, event.get("assessment"),
                        event.get("effort_low_minutes"), event.get("effort_high_minutes"))
                    if event.get("basis") not in ("human_confirmed", "agent_reported"):
                        continue
                except (ValueError, TypeError):
                    continue
                if key not in assessments or order > assessments[key][0]:
                    assessments[key] = (order, event)
            tasks[key] = min(tasks.get(key, ts), ts)
            if kind == "ci_guardrail_report":
                if key not in linked_reports or order > linked_reports[key][0]:
                    linked_reports[key] = (order, event)

        cohort = sorted(key for key, first in tasks.items() if first >= cutoff)
        latest = [assessments[key][1] for key in cohort if key in assessments]
        assessed = [e for e in latest if e["assessment"] != "not_assessed"]
        useful = sum(e["assessment"] == "useful" for e in assessed)
        ranged = [e for e in assessed if e.get("effort_low_minutes") is not None]
        low = sum(e["effort_low_minutes"] for e in ranged) if ranged else None
        high = sum(e["effort_high_minutes"] for e in ranged) if ranged else None
        basis_counts = {basis: sum(e["basis"] == basis for e in assessed)
                        for basis in ("human_confirmed", "agent_reported")}
        range_basis = {basis: sum(e["basis"] == basis for e in ranged)
                       for basis in basis_counts}
        reports = unlinked_reports + [linked_reports[key][1] for key in cohort if key in linked_reports]
        found = blocking = fixed = 0
        differences = []
        for event in reports:
            found += cls._count(event.get("violations_found"))
            blocking += cls._count(event.get("violations_blocking"))
            fixed += cls._count(event.get("violations_fixed_before_merge"))
            baseline = cls._float_or_none(event.get("cycle_time_baseline_minutes"))
            actual = cls._float_or_none(event.get("cycle_time_actual_minutes"))
            if (baseline is not None and actual is not None
                    and 0 <= baseline <= MAX_DURATION_MINUTES
                    and 0 <= actual <= MAX_DURATION_MINUTES):
                differences.append(baseline - actual)
        coverage = {"assessed_tasks": len(assessed), "total_tasks": len(cohort),
                    "label": f"{len(assessed)} of {len(cohort)} assessed"}
        return {
            "project": project or "all", "window_days": days,
            "activity": {"search_events": search_events, "search_hits": search_hits,
                         "ci_reports": ci_reports, "evidence": "Operational activity, not time saved"},
            "reuse": {"label": "Useful knowledge reused", "useful_tasks": useful,
                      "not_useful_tasks": len(assessed) - useful,
                      "not_assessed_tasks": len(cohort) - len(assessed),
                      "status": "assessed" if assessed else "not_assessed",
                      "coverage": coverage, "basis_counts": basis_counts},
            "findings": {"label": "Findings fixed before merge", "reported_fixed": fixed,
                         "reported_found": found, "reported_blocking": blocking,
                         "report_count": len(reports), "evidence": "Reported counts, not regressions avoided",
                         "unlinked_report_count": len(unlinked_reports)},
            "effort_range": {"label": "Estimated effort avoided",
                             "status": "estimated" if ranged else "not_assessed",
                             "low_minutes": low, "high_minutes": high,
                             "low_hours": round(low / 60, 4) if low is not None else None,
                             "high_hours": round(high / 60, 4) if high is not None else None,
                             "range_tasks": len(ranged), "coverage": coverage,
                             "basis_counts": range_basis,
                             "evidence": "Optional reported estimates; not measured or causal savings"},
            "reported_duration": {"label": "Reported task duration difference",
                                  "count": len(differences),
                                  "difference_minutes": round(sum(differences), 2) if differences else None,
                                  "evidence": "Baseline minus actual, including negatives; not causal; never added to effort"},
            "methodology": {
                "version": 2,
                "task_identity": "Exact project + stable task_id; search activity never creates tasks",
                "window": "Tasks first explicitly recorded in window; latest assessment/report as of now; corrections do not reset task date",
                "corrections": "Latest server timestamp, then event_id; one assessment and CI report per task",
                "coverage": "Useful and not useful are assessed; not assessed is excluded from assessed coverage",
                "effort": "Sum explicit ranges on latest assessed tasks only; missing ranges excluded, never extrapolated",
                "scenarios": {key: {"low_minutes": value[0], "high_minutes": value[1]}
                              for key, value in EFFORT_SCENARIOS.items()},
                "scenario_evidence": "Illustrative user-selected scenarios, NOT benchmarks; no automatic choice",
                "legacy_ci": "Without stable task IDs, reports cannot be task-deduplicated",
                "legacy_estimates": "unsupported; deprecated savings and regressions_avoided are null",
            },
            # Keep operational keys for existing callers, never legacy ROI conversions.
            "search_events": search_events, "search_hits": search_hits, "ci_reports": ci_reports,
            "guardrail_violations_found": found, "guardrail_violations_blocking": blocking,
            "regressions_avoided": None, "cycle_time_minutes_saved_observed": None,
            "estimated_time_saved_minutes": None, "estimated_time_saved_hours": None,
            "assumptions": {"status": "unsupported", "lookup_minutes_per_search_hit": None,
                            "minutes_saved_per_premerge_guardrail_fix": None},
        }

    @staticmethod
    def _count(value: Any) -> int:
        if type(value) is not int or not 0 <= value <= MAX_FINDINGS:
            return 0
        return value

    def _iter_events(self, project: str | None):
        with self._lock:
            if not self._events_path.exists():
                return []
            lines = self._events_path.read_text(encoding="utf-8").splitlines()

        parsed: list[dict[str, Any]] = []
        for line in lines:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            if project and event.get("project") != project:
                continue
            parsed.append(event)
        return parsed

    @staticmethod
    def _parse_ts(value: Any) -> datetime | None:
        if not isinstance(value, str) or not value:
            return None
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt

    @staticmethod
    def _int(value: Any) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _float_or_none(value: Any) -> float | None:
        try:
            if value is None or isinstance(value, bool):
                return None
            result = float(value)
            return result if math.isfinite(result) else None
        except (TypeError, ValueError, OverflowError):
            return None

    @staticmethod
    def _normalize_project(values: Any) -> dict:
        normalized = _project_defaults()
        if not isinstance(values, dict):
            return normalized

        for key, default in normalized.items():
            if key not in values:
                continue
            if isinstance(default, int):
                try:
                    normalized[key] = int(values[key])
                except (TypeError, ValueError):
                    normalized[key] = default
            else:
                normalized[key] = str(values[key] or "")
        return normalized
