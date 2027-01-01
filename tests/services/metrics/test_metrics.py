import os
import tempfile
import unittest

from matrix_alice.config import Settings
from matrix_alice.integrations.storage.metrics_store import MetricsStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.metrics.service import MetricsService, _percentile


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "metrics.sqlite3")
        self.db = SqliteDatabase(self.db_path)
        self.store = MetricsStore(self.db)
        self.settings = Settings(metrics_enabled=True)
        self.service = MetricsService(self.settings, self.store)

    def tearDown(self):
        self.db.close()
        self.tmpdir.cleanup()

    def test_percentile_helper(self):
        self.assertEqual(_percentile([], 50), 0)
        self.assertEqual(_percentile([100], 95), 100)
        self.assertEqual(_percentile([100, 200, 300, 400], 50), 250)
        self.assertEqual(_percentile([100, 200, 300, 400], 95), 385)

    def test_record_and_summary(self):
        base = 1_700_000_000.0
        self.store.record(
            "request",
            ts=base + 1,
            path="/webhook",
            tier="quick",
            model="m-fast",
            inline=True,
            total_ms=100,
            jev_ms=20,
            ok=True,
        )
        self.store.record(
            "request",
            ts=base + 2,
            path="/webhook",
            tier="standard",
            model="m-std",
            total_ms=300,
            jev_ms=40,
            ok=True,
        )
        self.store.record(
            "request",
            ts=base + 3,
            path="/webhook",
            tier="standard",
            model="m-fast",
            total_ms=500,
            jev_ms=60,
            ok=False,
        )
        self.store.record(
            "answer",
            ts=base + 4,
            path="/answer",
            tier="standard",
            model="m-std",
            answer_ms=200,
            ok=True,
        )

        summary = self.service.summary(days=7, now=base + 10)
        self.assertEqual(set(summary), {
            "total", "errors", "by_path", "by_tier", "by_model",
        })
        self.assertEqual(summary["total"], 4)
        self.assertEqual(summary["errors"], 1)
        self.assertEqual(
            summary["by_path"]["/webhook"],
            {
                "count": 3,
                "errors": 1,
                "avg_ms": 300,
                "p50_ms": 300,
                "p95_ms": 480,
            },
        )
        self.assertEqual(
            summary["by_path"]["/answer"],
            {
                "count": 1,
                "errors": 0,
                "avg_ms": 200,
                "p50_ms": 200,
                "p95_ms": 200,
            },
        )
        self.assertEqual(summary["by_tier"]["quick"]["count"], 1)
        self.assertEqual(summary["by_tier"]["quick"]["avg_ms"], 100)
        self.assertEqual(summary["by_tier"]["standard"]["count"], 3)
        self.assertEqual(summary["by_tier"]["standard"]["errors"], 1)
        self.assertEqual(summary["by_model"]["m-fast"]["count"], 2)
        self.assertEqual(summary["by_model"]["m-fast"]["errors"], 1)
        self.assertEqual(summary["by_model"]["m-fast"]["avg_ms"], 300)
        self.assertEqual(summary["by_model"]["m-fast"]["p50_ms"], 300)
        self.assertEqual(summary["by_model"]["m-fast"]["p95_ms"], 480)

    def test_service_records_requests_and_answers(self):
        self.service.record_request(
            "/webhook",
            user_id="u1",
            tier="quick",
            model="m1",
            inline=True,
            total_ms=120,
            jev_ms=15,
            ok=True,
            detail="ok",
        )
        self.service.record_answer(
            "/answer",
            user_id="u1",
            tier="quick",
            model="m1",
            answer_ms=80,
            ok=True,
        )
        rows = self.service.recent(10)
        self.assertEqual(len(rows), 2)
        # newest first
        self.assertEqual(rows[0]["kind"], "answer")
        self.assertEqual(rows[0]["answer_ms"], 80)
        self.assertEqual(rows[0]["total_ms"], 0)
        self.assertTrue(rows[0]["ok"])
        self.assertEqual(rows[1]["kind"], "request")
        self.assertEqual(rows[1]["path"], "/webhook")
        self.assertEqual(rows[1]["user_id"], "u1")
        self.assertEqual(rows[1]["tier"], "quick")
        self.assertEqual(rows[1]["model"], "m1")
        self.assertTrue(rows[1]["inline"])
        self.assertEqual(rows[1]["total_ms"], 120)
        self.assertEqual(rows[1]["jev_ms"], 15)
        self.assertEqual(rows[1]["detail"], "ok")
        self.assertTrue(rows[1]["id"] > 0)

    def test_store_recent_rows_since_and_purge(self):
        self.store.record("request", ts=10.0, path="/a", total_ms=10)
        self.store.record("request", ts=20.0, path="/b", total_ms=20)
        self.store.record("request", ts=30.0, path="/c", total_ms=30)
        self.assertEqual(
            [row["path"] for row in self.store.recent(2)], ["/c", "/b"]
        )
        self.assertEqual(
            [row["path"] for row in self.store.rows_since(20.0)],
            ["/b", "/c"],
        )
        self.assertEqual(self.store.purge_before(20.0), 1)
        self.assertEqual(
            [row["path"] for row in self.store.recent(10)], ["/c", "/b"]
        )
        self.assertEqual(self.store.recent(0), [])

    def test_summary_window_and_days_clamp(self):
        now = 1_700_000_000.0
        self.store.record(
            "request", ts=now - 10 * 86400, path="/old", total_ms=1000
        )
        self.store.record(
            "request", ts=now - 100, path="/new", total_ms=50
        )
        self.store.record(
            "request", ts=now + 500, path="/future", total_ms=70
        )
        summary = self.service.summary(days=7, now=now)
        self.assertEqual(summary["total"], 1)
        self.assertEqual(list(summary["by_path"]), ["/new"])
        self.assertEqual(summary["by_path"]["/new"]["avg_ms"], 50)

        # days below 1 clamps to one day
        summary_one = self.service.summary(days=0, now=now)
        self.assertEqual(summary_one["total"], 1)
        self.assertEqual(list(summary_one["by_path"]), ["/new"])

    def test_disabled_service_is_noop(self):
        disabled = MetricsService(
            Settings(metrics_enabled=False), self.store
        )
        self.assertFalse(disabled.enabled)
        self.assertTrue(self.service.enabled)
        disabled.record_request("/webhook", total_ms=100)
        disabled.record_answer("/answer", answer_ms=100)
        self.assertEqual(self.store.recent(), [])
        self.assertEqual(disabled.summary(days=7, now=1_700_000_000.0)["total"], 0)
        self.assertEqual(disabled.recent(), [])

    def test_missing_store_is_safe(self):
        service = MetricsService(Settings(metrics_enabled=True), None)
        self.assertTrue(service.enabled)
        service.record_request("/webhook", total_ms=10)
        service.record_answer("/webhook", answer_ms=10)
        self.assertEqual(
            service.summary(),
            {
                "total": 0,
                "errors": 0,
                "by_path": {},
                "by_tier": {},
                "by_model": {},
            },
        )
        self.assertEqual(service.recent(), [])


if __name__ == "__main__":
    unittest.main()
