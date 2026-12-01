"""Task evidence is explicit, project-scoped and never a hit-to-time conversion."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from flaiwheel.telemetry import TelemetryStore


def test_missing_assessment_stays_unknown_despite_searches_and_findings(tmp_path):
    store = TelemetryStore(str(tmp_path))
    for _ in range(20):
        store.append_event("search_result", "one", {"hit": True, "task_id": "read"})
    store.record_ci_report("one", violations_found=10, violations_fixed_before_merge=8)
    store.record_task("one", "issue")
    metrics = store.compute_impact_metrics("one")
    assert metrics["activity"]["search_hits"] == 20
    assert metrics["reuse"]["coverage"] == {"assessed_tasks": 0, "total_tasks": 1, "label": "0 of 1 assessed"}
    assert metrics["reuse"]["status"] == "not_assessed"
    assert metrics["findings"]["reported_fixed"] == 8
    assert metrics["effort_range"]["low_hours"] is None
    assert metrics["effort_range"]["high_hours"] is None
    for key in ("regressions_avoided", "cycle_time_minutes_saved_observed",
                "estimated_time_saved_minutes", "estimated_time_saved_hours"):
        assert metrics[key] is None
    assert metrics["assumptions"]["status"] == "unsupported"


def test_task_duplicates_corrections_and_projects_count_once_after_restart(tmp_path):
    store = TelemetryStore(str(tmp_path))
    for _ in range(3):
        store.record_task("one", "same")
        store.record_assessment("one", "same", "useful", scenario="debug")
    store.record_assessment("two", "same", "useful", scenario="solution", human_confirmed=True)
    store.record_assessment("one", "same", "not_useful", 0, 0)
    store = TelemetryStore(str(tmp_path))
    one = store.compute_impact_metrics("one")
    assert one["reuse"]["useful_tasks"] == 0
    assert one["reuse"]["not_useful_tasks"] == 1
    assert one["reuse"]["coverage"]["total_tasks"] == 1
    assert one["effort_range"]["low_hours"] == 0
    assert one["effort_range"]["high_hours"] == 0
    all_projects = store.compute_impact_metrics(None)
    assert all_projects["reuse"]["coverage"]["total_tasks"] == 2
    assert all_projects["effort_range"]["high_minutes"] == 60
    store.record_assessment("one", "same", "not_assessed")
    assert store.compute_impact_metrics("one")["effort_range"]["high_hours"] is None


def test_effort_coverage_excludes_missing_ranges_and_durations_never_double_count(tmp_path):
    store = TelemetryStore(str(tmp_path))
    for task in range(8):
        store.record_task("one", str(task))
    store.record_assessment("one", "0", "useful", 15, 60)
    store.record_assessment("one", "1", "useful")
    store.record_assessment("one", "2", "not_useful")
    for _ in range(2):
        store.record_ci_report("one", "0", violations_fixed_before_merge=3,
                               cycle_time_baseline_minutes=60, cycle_time_actual_minutes=30)
    store.record_ci_report("one", "1", cycle_time_baseline_minutes=10, cycle_time_actual_minutes=50)
    metrics = store.compute_impact_metrics("one")
    assert metrics["reuse"]["coverage"]["label"] == "3 of 8 assessed"
    assert metrics["reuse"]["useful_tasks"] == 2
    assert metrics["effort_range"]["range_tasks"] == 1
    assert (metrics["effort_range"]["low_hours"], metrics["effort_range"]["high_hours"]) == (.25, 1)
    assert metrics["reported_duration"]["difference_minutes"] == -10
    assert metrics["reported_duration"]["count"] == 2
    assert metrics["findings"]["reported_fixed"] == 3
    assert metrics["activity"]["ci_reports"] == 3
    assert metrics["findings"]["report_count"] == 2


def test_server_envelope_cannot_be_overwritten_by_payload(tmp_path):
    store = TelemetryStore(str(tmp_path))
    event = store.append_event("search_result", "one", {
        "timestamp": "1900-01-01T00:00:00Z", "event_id": "client", "project": "two",
        "event_type": "task_assessment", "hit": True})
    assert event["project"] == "one"
    assert event["event_type"] == "search_result"
    assert event["event_id"] != "client"
    assert store.compute_impact_metrics("one")["activity"]["search_hits"] == 1


def _write_events(store, events):
    store._events_path.write_text("\n".join(json.dumps(e) for e in events) + "\n")


def test_window_uses_task_first_record_and_deterministic_latest_correction(tmp_path):
    store = TelemetryStore(str(tmp_path))
    now = datetime.now(timezone.utc)
    def event(task, days, event_id, kind="task_assessment", **fields):
        return {"project": "one", "task_id": task, "timestamp": (now - timedelta(days=days)).isoformat(),
                "event_id": event_id, "event_type": kind, "assessment": "useful", "basis": "agent_reported", **fields}
    records = [event("old", 60, "old", kind="task_recorded"),
               event("old", 1, "old-correction"),
               event("current", 1, "z", assessment="not_useful"),
               event("current", 1, "a"),
               event("future", -1, "future"),
               event("invalid", 0, "invalid", timestamp="not-an-instant")]
    _write_events(store, records)
    first = store.compute_impact_metrics("one")
    assert first["reuse"]["coverage"]["total_tasks"] == 1
    assert first["reuse"]["not_useful_tasks"] == 1
    _write_events(store, list(reversed(records)))
    assert store.compute_impact_metrics("one")["reuse"] == first["reuse"]
    assert store.compute_impact_metrics("one", days=90)["reuse"]["coverage"]["total_tasks"] == 2


def test_replayed_event_id_and_invalid_legacy_values_do_not_inflate_evidence(tmp_path):
    store = TelemetryStore(str(tmp_path))
    ci = store.record_ci_report("one", "issue", violations_fixed_before_merge=2,
                                cycle_time_baseline_minutes=10, cycle_time_actual_minutes=20)
    with store._events_path.open("a") as f:
        f.write(json.dumps(ci) + "\n")
    store.append_event("ci_guardrail_report", "one", {"violations_fixed_before_merge": -99,
        "cycle_time_baseline_minutes": -1, "cycle_time_actual_minutes": 1})
    store.append_event("ci_guardrail_report", "one", {"cycle_time_baseline_minutes": "inf", "cycle_time_actual_minutes": 1})
    metrics = store.compute_impact_metrics("one")
    assert metrics["findings"]["reported_fixed"] == 2
    assert metrics["reported_duration"]["count"] == 1
    assert metrics["reported_duration"]["difference_minutes"] == -10


@pytest.mark.parametrize("fields", [
    {"effort_low_minutes": -1, "effort_high_minutes": 5},
    {"effort_low_minutes": 5, "effort_high_minutes": 1},
    {"effort_low_minutes": 1},
    {"effort_low_minutes": float("nan"), "effort_high_minutes": 2},
    {"effort_low_minutes": 1, "effort_high_minutes": float("inf")},
    {"effort_low_minutes": 0, "effort_high_minutes": 10081},
    {"effort_low_minutes": 0, "effort_high_minutes": 10**400},
    {"effort_low_minutes": True, "effort_high_minutes": 5},
    {"scenario": "guess"},
    {"scenario": "lookup", "effort_low_minutes": 1},
])
def test_invalid_ranges_are_rejected_without_writing(tmp_path, fields):
    store = TelemetryStore(str(tmp_path))
    with pytest.raises(ValueError):
        store.record_assessment("one", "task", "useful", **fields)
    assert not store._events_path.exists()


@pytest.mark.parametrize("assessment", ["not_assessed", "not_useful"])
def test_unassessed_or_not_useful_does_not_claim_positive_effort(tmp_path, assessment):
    with pytest.raises(ValueError):
        TelemetryStore(str(tmp_path)).record_assessment("one", "task", assessment, scenario="debug")


@pytest.mark.parametrize("fields", [{"violations_found": -1}, {"violations_found": 1000001},
    {"cycle_time_baseline_minutes": -1}, {"cycle_time_actual_minutes": float("nan")},
    {"cycle_time_actual_minutes": 525601}])
def test_invalid_ci_reports_rejected(tmp_path, fields):
    with pytest.raises(ValueError):
        TelemetryStore(str(tmp_path)).record_ci_report("one", **fields)


@pytest.mark.parametrize("days", [0, -1, 366, float("nan"), "30", True])
def test_window_bounds_are_explicit(tmp_path, days):
    with pytest.raises(ValueError):
        TelemetryStore(str(tmp_path)).compute_impact_metrics("one", days)


def test_empty_fallback_has_unknown_evidence_without_creating_storage():
    metrics = TelemetryStore.empty_impact_metrics("one")
    assert metrics["effort_range"]["status"] == "not_assessed"
    assert metrics["estimated_time_saved_hours"] is None
