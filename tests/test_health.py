"""Tests for the HealthTracker."""
import logging
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from flaiwheel import health as health_module
from flaiwheel.health import PUSH_FAILURE_THRESHOLD


class TestRecordSearch:
    def test_hit_increments(self, health):
        health.record_search("search_docs", True)
        s = health.status
        assert s["searches_total"] == 1
        assert s["searches_hits"] == 1
        assert s["searches_misses"] == 0
        assert s["searches_by_tool"]["search_docs"] == 1

    def test_miss_increments(self, health):
        health.record_search("search_docs", False)
        s = health.status
        assert s["searches_total"] == 1
        assert s["searches_hits"] == 0
        assert s["searches_misses"] == 1

    def test_multiple_tools(self, health):
        health.record_search("search_docs", True)
        health.record_search("search_bugfixes", False)
        health.record_search("search_by_type", True)
        s = health.status
        assert s["searches_total"] == 3
        assert s["searches_hits"] == 2
        assert s["searches_misses"] == 1
        assert s["searches_by_tool"]["search_docs"] == 1
        assert s["searches_by_tool"]["search_bugfixes"] == 1
        assert s["searches_by_tool"]["search_by_type"] == 1

    def test_unknown_tool_not_tracked_per_tool(self, health):
        health.record_search("search_tests", True)
        s = health.status
        assert s["searches_total"] == 1
        assert "search_tests" not in s["searches_by_tool"]

    def test_last_search_at_set(self, health):
        assert health.status["last_search_at"] is None
        health.record_search("search_docs", True)
        assert health.status["last_search_at"] is not None


class TestRecordQuality:
    def test_stores_values(self, health):
        health.record_quality(score=85, critical=1, warnings=2, info=3)
        s = health.status
        assert s["quality_score"] == 85
        assert s["quality_issues_critical"] == 1
        assert s["quality_issues_warnings"] == 2
        assert s["quality_issues_info"] == 3

    def test_defaults_to_zero(self, health):
        health.record_quality(score=100)
        s = health.status
        assert s["quality_issues_critical"] == 0
        assert s["quality_issues_warnings"] == 0
        assert s["quality_issues_info"] == 0


class TestRecordIndex:
    def test_success(self, health):
        health.record_index(ok=True, chunks=42, files=5)
        s = health.status
        assert s["last_index_ok"] is True
        assert s["last_index_chunks"] == 42
        assert s["last_index_files"] == 5
        assert s["last_index_at"] is not None

    def test_failure(self, health):
        health.record_index(ok=False, error="disk full")
        s = health.status
        assert s["last_index_ok"] is False
        assert s["last_index_error"] == "disk full"


class TestRecordSkippedFiles:
    def test_stores_list(self, health):
        skipped = [{"file": "bad.md", "reason": "critical issue"}]
        health.record_skipped_files(skipped)
        assert health.status["skipped_files"] == skipped

    def test_replaces_previous(self, health):
        health.record_skipped_files([{"file": "a.md", "reason": "x"}])
        health.record_skipped_files([{"file": "b.md", "reason": "y"}])
        assert len(health.status["skipped_files"]) == 1
        assert health.status["skipped_files"][0]["file"] == "b.md"


class TestIsHealthy:
    def test_initially_unhealthy(self, health):
        assert health.is_healthy is False

    def test_healthy_after_good_index(self, health):
        health.record_index(ok=True, chunks=10)
        assert health.is_healthy is True

    def test_unhealthy_after_bad_index(self, health):
        health.record_index(ok=True, chunks=10)
        health.record_index(ok=False, error="fail")
        assert health.is_healthy is False


class TestPushFailureStreak:
    """`last_push_ok` alone cannot distinguish one blip from weeks of failure —
    the next attempt overwrites it. The streak counter is what lets sustained
    failure escalate instead of staying invisible (2026-08-19 incident)."""

    def test_starts_at_zero(self, health):
        assert health.status["push_failures_consecutive"] == 0

    def test_failures_accumulate(self, health):
        for _ in range(3):
            health.record_push(ok=False, error="rejected")
        assert health.status["push_failures_consecutive"] == 3

    def test_success_resets_streak(self, health):
        health.record_push(ok=False, error="rejected")
        health.record_push(ok=False, error="rejected")
        health.record_push(ok=True)
        assert health.status["push_failures_consecutive"] == 0

    def test_single_failure_does_not_degrade(self, health):
        """One failure is usually transient — don't cry wolf."""
        health.record_index(ok=True, chunks=10)
        health.record_push(ok=False, error="transient")
        assert health.is_healthy is True

    def test_sustained_failure_degrades_health(self, health):
        health.record_index(ok=True, chunks=10)
        for _ in range(PUSH_FAILURE_THRESHOLD):
            health.record_push(ok=False, error="non-fast-forward")
        assert health.is_healthy is False

    def test_recovery_restores_health(self, health):
        health.record_index(ok=True, chunks=10)
        for _ in range(PUSH_FAILURE_THRESHOLD):
            health.record_push(ok=False, error="non-fast-forward")
        health.record_push(ok=True)
        assert health.is_healthy is True


class TestThreadSafety:
    def test_concurrent_search_recording(self, health):
        """Verify no data corruption under concurrent writes."""
        def record_many():
            for _ in range(100):
                health.record_search("search_docs", True)

        threads = [threading.Thread(target=record_many) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert health.status["searches_total"] == 1000
        assert health.status["searches_hits"] == 1000


class TestZombieMonitoring:
    def test_proc_parsing_and_vanished_process(self, tmp_path, monkeypatch):
        monkeypatch.setattr(health_module.sys, "platform", "linux")
        for pid, stat in [("1", b"1 (normal) S 0"),
                          ("2", b"2 (name ) with spaces) Z 1"),
                          ("3", b"3 (other) Z 1")]:
            (tmp_path / pid).mkdir()
            (tmp_path / pid / "stat").write_bytes(stat)
        (tmp_path / "4").mkdir()  # Process disappeared before reading stat.
        (tmp_path / "not-a-pid").mkdir()
        assert health_module.count_zombies(tmp_path) == 2

    def test_unavailable_proc_and_invalid_stat(self, tmp_path, monkeypatch):
        monkeypatch.setattr(health_module.sys, "platform", "darwin")
        assert health_module.count_zombies(tmp_path) is None
        monkeypatch.setattr(health_module.sys, "platform", "linux")
        assert health_module.count_zombies(tmp_path / "missing") is None
        (tmp_path / "1").mkdir()
        (tmp_path / "1" / "stat").write_text("malformed")
        assert health_module.count_zombies(tmp_path) is None

    def test_inaccessible_stat_is_unknown(self, tmp_path, monkeypatch):
        monkeypatch.setattr(health_module.sys, "platform", "linux")
        (tmp_path / "1").mkdir()
        (tmp_path / "1" / "stat").mkdir()
        assert health_module.count_zombies(tmp_path) is None

    def test_warning_once_per_elevated_episode(self, monkeypatch, caplog):
        samples = iter([499, 500, 501, None, 500, 499, 500])
        monkeypatch.setattr(health_module, "count_zombies", lambda: next(samples))
        monitor = health_module.ZombieMonitor()
        with caplog.at_level(logging.WARNING, logger=health_module.__name__):
            assert [monitor.count() for _ in range(7)] == [499, 500, 501, None, 500, 499, 500]
        assert len(caplog.records) == 2

    @pytest.mark.parametrize("project,has_default,expected_status", [
        (None, False, "ok"), (None, True, "ok"),
        ("example", True, "ok"), ("missing", False, "error"),
    ])
    @pytest.mark.parametrize("count", [17, None])
    def test_health_response_includes_count(self, monkeypatch, project, has_default, expected_status, count):
        from flaiwheel.web import create_web_app

        monkeypatch.setattr(health_module, "count_zombies", lambda: count)
        tracker = health_module.HealthTracker()
        tracker.record_index(ok=True)
        ctx = SimpleNamespace(name="example", health=tracker,
                              indexer=SimpleNamespace(collection=SimpleNamespace(count=lambda: 1)))
        registry = Mock()
        registry.resolve.side_effect = lambda name: ctx if has_default and name == "example" else None
        registry.get_default.return_value = ctx if has_default else None
        registry.all.return_value = [ctx] if has_default else []
        registry.__len__ = Mock(return_value=int(has_default))
        app = create_web_app(Mock(), registry, threading.Lock(), Mock())
        response = TestClient(app).get("/health", params={"project": project} if project else {})
        assert response.status_code == 200
        assert response.json()["status"] == expected_status
        assert response.json()["zombie_count"] == count
