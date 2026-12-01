# Impact methodology

Flaiwheel separates **observed activity**, **assessed knowledge reuse**, **estimated effort avoided** and **reported CI findings**. A search result is evidence of retrieval, not proof that it was used, saved time or prevented a regression. This methodology describes the task-focused impact model introduced in v3.22.0.

## What the numbers mean

| Signal | Basis | What it does not establish |
| --- | --- | --- |
| Search activity | Recorded searches, results and misses in the selected window | Task completion, useful reuse or productivity gain |
| Useful knowledge reused | Latest explicit `useful` assessment for each recorded task | That every hit was useful, or that a bug/regression was prevented |
| Assessment coverage | Tasks assessed `useful` or `not_useful` / explicitly recorded tasks | Coverage of all engineering work or of all searches |
| Estimated effort avoided | Optional low–high minute range on the latest task assessment | Measured working time, a calibrated benchmark or a causal saving |
| Findings fixed before merge (reported) | CI-submitted findings/fixes | Independently verified fixes or confirmed regressions avoided |
| Reported duration difference | Submitted baseline minus actual duration, including negative differences | An experiment, a comparable baseline or additional effort savings |

A useful assessment may have no effort estimate. Missing estimates remain **Not assessed yet**, not zero. The report shows the number of tasks with ranges separately from assessment coverage. It never extrapolates an assessed sample to unassessed tasks, converts relevance scores to confidence, or rewards additional searches with minutes. Reported duration differences are not added to estimated effort avoided.

## Record a task, then assess it

The project `my-app` and task `BUG-123` below are fictional examples, not internal identifiers. All routes require the service's existing authentication and an explicit project. `GET /api/impact?project=my-app&days=30` returns separate `activity`, `reuse`, `findings`, `effort_range`, `reported_duration` and `methodology` groups. The window accepts 1–365 days.

1. Register a stable project-local task with `POST /api/impact/tasks?project=my-app` and body `{"task_id":"BUG-123"}`. An assessment or task-linked CI report also records that task; searches never do.
2. Submit `useful`, `not_useful` or `not_assessed` to `POST /api/impact/assessments?project=my-app`.
3. Add a range only if the task evidence supports an estimate. For example:

```json
{
  "task_id": "BUG-123",
  "assessment": "useful",
  "effort_low_minutes": 5,
  "effort_high_minutes": 20
}
```

This ordinary route always records **agent-reported**, even with administrator Basic credentials. Explicit human confirmation uses `POST /api/impact/assessments/human?project=my-app` with the same body and requires administrator Basic authentication. The server assigns the basis, timestamp and event ID; callers cannot assign privileged provenance through the body. Responses acknowledge persistence and include the assigned basis.

**Human-confirmed** and **agent-reported** describe the credential/workflow route, not independent attestation of benefit or proof of biological humanity. Keep administrator credentials out of agent configuration. Reports show the basis counts instead of silently treating agent claims or old CI reports as human-confirmed.

### Optional illustrative ranges

Instead of explicit minute bounds, a useful assessment can select one `scenario`:

| Scenario | Illustrative effort avoided |
| --- | --- |
| `lookup` — finding a known detail | 1–5 minutes |
| `context` — reconstructing context | 5–20 minutes |
| `solution` — reusing a documented solution | 15–60 minutes |
| `debug` — avoiding a repeated investigation | 30–120 minutes |

These are **chosen examples, not calibrated defaults or research-derived benchmarks**. They apply only when the caller explicitly selects a scenario; search type, hit count and bugfix labels never select one automatically. A scenario and explicit minute bounds are mutually exclusive. Explicit ranges must be ordered, nonnegative and at most 10,080 minutes. Positive ranges require `useful`; `not_useful` may use an explicit 0–0 range or no range. `not_assessed` cannot carry a range.

The aggregate adds only the latest submitted ranges' lower and upper bounds. It is an illustrative assessment interval, not a statistical confidence interval. A task may have unreported review, correction or integration costs; the range does not independently measure net benefit.

## Identity, duplicates, corrections and windows

- **Identity is project + stable task ID.** Repeated reports for that task do not create more tasks. Use an issue/work-item ID consistently; Flaiwheel cannot discover that two different IDs describe the same work, or deduplicate work across projects.
- **The cohort uses first explicit recording.** Registration, assessment or task-linked CI first records the task. The selected window includes tasks first recorded in it; subsequent searches, reports and corrections do not move that first-recorded date.
- **Latest assessment wins.** Server timestamp and event ID order corrections. A new assessment replaces the previous one, rather than adding another benefit. `not_assessed`, or `useful` without a range, removes a former range. Historical-window task reports use the latest assessment as of now; they are not an as-of reconstruction.
- **Coverage has a declared denominator.** For example, 3 assessed tasks out of 8 recorded tasks with only 1 range is not 8 useful tasks or 8 effort estimates. `not_assessed` is unassessed, not a negative result.
- **CI is a separate observation.** `POST /api/impact/ci-reports?project=my-app` accepts findings/fixes, optional baseline/actual durations and an optional `task_id`. The latest task-linked CI report counts once per task. Unlinked legacy reports remain reported observations; without stable task identity they cannot be deduplicated as tasks. Neither kind confirms knowledge reuse.

The compatibility routes `/api/impact-metrics` and `/api/telemetry/ci-guardrail-report` remain available. Unsupported legacy time-saved and regressions-avoided estimates are null, not retained as factual outcomes. Existing telemetry persists under `<vectorstore>/telemetry`; preserve it during upgrades.

## Interpretation and official references

Use the report to inspect evidence and identify missing assessments, not rank individuals or assert ROI. Task selection, self-reporting, incomplete coverage, overlapping work, parallel agents and inconsistent counterfactual baselines limit interpretation. Validate important conclusions against local work evidence and delivery/quality outcomes; do not infer causation from usage alone.

The following official sources inform these cautions; none calibrates Flaiwheel's illustrative minute ranges:

- [DX — AI impact](https://docs.getdx.com/reports/ai-impact/): distinguishes usage/cohort comparisons from reported time savings and lifecycle measurements; associations can have other causes.
- [DORA — Software delivery performance metrics](https://dora.dev/guides/dora-metrics/): evaluates delivery throughput and instability in application/service context, not a single usage or individual-output score.
- [METR — Developer productivity experiment update, 24 February 2026](https://metr.org/blog/2026-02-24-uplift-update/): explains selection bias, self-reporting and concurrent-agent timing limits that make universal productivity estimates unreliable.
