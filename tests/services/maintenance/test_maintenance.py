import threading
import time
import unittest

from matrix_alice.config import Settings
from matrix_alice.services.maintenance import MaintenanceService


class FakeMetricsStore:
    def __init__(self):
        self.cutoffs = []

    def purge_before(self, cutoff):
        self.cutoffs.append(cutoff)
        return 2


class FakeMemory:
    def __init__(self):
        self.calls = 0

    def prune(self):
        self.calls += 1
        return {"transcript_pruned": 7, "facts_expired": 1}


class FakeJobs:
    def __init__(self):
        self.recovered = 0
        self.purged = 0

    def recover_stale(self, stale_seconds=3600, now=None):
        self.recovered += 1
        return ["j1"]

    def purge_old(self, before=None, days=30):
        self.purged += 1
        return 3


class FakeAudit:
    def __init__(self):
        self.purged = 0

    def purge_before(self, before):
        self.purged = 1
        return 4


class FakeOutbox:
    def __init__(self):
        self.calls = 0

    def purge_delivered(self, before=None):
        self.calls += 1
        return 5


class MaintenanceTests(unittest.TestCase):
    def test_run_once_prunes_and_recovers(self):
        settings = Settings(
            metrics_retention_days=7,
            jobs_retention_days=14,
            audit_retention_days=30,
        )
        metrics = FakeMetricsStore()
        memory = FakeMemory()
        jobs = FakeJobs()
        audit = FakeAudit()
        outbox = FakeOutbox()
        service = MaintenanceService(
            settings,
            metrics_store=metrics,
            memory=memory,
            jobs=jobs,
            audit=audit,
            outbox=outbox,
        )
        now = 10_000_000.0
        summary = service.run_once(now=now)
        self.assertEqual(summary["metrics_purged"], 2)
        self.assertEqual(summary["transcript_pruned"], 7)
        self.assertEqual(summary["facts_expired"], 1)
        self.assertEqual(summary["stale_jobs_recovered"], 1)
        self.assertEqual(summary["jobs_purged"], 3)
        self.assertEqual(summary["audit_purged"], 4)
        self.assertEqual(summary["outbox_purged"], 5)
        self.assertEqual(summary["errors"], [])
        self.assertEqual(metrics.cutoffs, [now - 7 * 86400.0])
        self.assertEqual(service.run_count, 1)
        self.assertEqual(service.last_run, now)
        self.assertEqual(service.status()["last_summary"]["jobs_purged"], 3)

    def test_run_once_captures_component_errors(self):
        class BrokenMetrics:
            def purge_before(self, cutoff):
                raise RuntimeError("boom")

        class BrokenMemory:
            def prune(self):
                raise RuntimeError("memory boom")

        service = MaintenanceService(
            Settings(),
            metrics_store=BrokenMetrics(),
            memory=BrokenMemory(),
        )
        summary = service.run_once(now=1000)
        self.assertEqual(len(summary["errors"]), 2)
        self.assertTrue(any("metrics:" in e for e in summary["errors"]))
        self.assertTrue(any("memory:" in e for e in summary["errors"]))

    def test_start_stop_and_disabled(self):
        disabled = MaintenanceService(Settings(maintenance_enabled=False))
        self.assertIsNone(disabled.start())
        self.assertFalse(disabled.running)

        settings = Settings(maintenance_enabled=True, maintenance_interval=0.05)
        service = MaintenanceService(settings)
        thread = service.start()
        self.assertIsNotNone(thread)
        deadline = time.time() + 2.0
        while service.run_count < 1 and time.time() < deadline:
            time.sleep(0.01)
        service.stop(timeout=1.0)
        self.assertGreaterEqual(service.run_count, 1)
        self.assertFalse(service.running)


if __name__ == "__main__":
    unittest.main()
