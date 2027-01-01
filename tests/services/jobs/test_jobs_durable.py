import json
import os
import tempfile
import unittest

from matrix_alice.config import Settings
from matrix_alice.integrations.storage import JobStore, SqliteDatabase
from matrix_alice.services.jobs import JobService


class JobStoreDurableTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.db = SqliteDatabase(os.path.join(self.tmpdir.name, "jobs.sqlite3"))
        self.addCleanup(self.db.close)
        self.store = JobStore(self.db)

    def test_migration_adds_new_columns_to_existing_table(self):
        legacy_path = os.path.join(self.tmpdir.name, "legacy.sqlite3")
        legacy_db = SqliteDatabase(legacy_path)
        self.addCleanup(legacy_db.close)
        legacy_db.executescript(
            """
            CREATE TABLE jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                command TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'running',
                background INTEGER NOT NULL DEFAULT 0,
                started_at REAL NOT NULL,
                finished_at REAL,
                result TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT ''
            );
            """
        )
        legacy_id = legacy_db.execute(
            """
            INSERT INTO jobs
                (user_id, command, status, background, started_at,
                 finished_at, result, error)
            VALUES ('u1', 'старая задача', 'running', 0, 100.0, NULL, '', '')
            """
        )
        migrated = JobStore(legacy_db)
        job = migrated.get(legacy_id)
        self.assertIsNotNone(job)
        self.assertEqual(job["command"], "старая задача")
        self.assertEqual(job["attempts"], 1)
        self.assertEqual(job["max_attempts"], 3)
        self.assertEqual(job["updated_at"], 100.0)
        self.assertEqual(job["session_id"], "")
        self.assertEqual(job["kind"], "")
        self.assertEqual(job["payload"], "")
        migrated.finish(legacy_id, "done", result="ок", finished_at=120.0)
        job = migrated.get(legacy_id)
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["updated_at"], 120.0)

    def test_create_new_fields_and_mark_methods(self):
        job_id = self.store.create(
            "u1",
            "проверь диск",
            background=True,
            started_at=50.0,
            kind="agent",
            session_id="sess-42",
            payload={"disk": "/"},
            max_attempts=2,
        )
        job = self.store.get(job_id)
        self.assertEqual(job["kind"], "agent")
        self.assertEqual(job["session_id"], "sess-42")
        self.assertEqual(json.loads(job["payload"]), {"disk": "/"})
        self.assertEqual(job["attempts"], 1)
        self.assertEqual(job["max_attempts"], 2)

        updated = self.store.mark_status(
            job_id,
            "running",
            error="ещё работаю",
            updated_at=60.0,
        )
        self.assertEqual(updated["error"], "ещё работаю")
        self.assertEqual(updated["updated_at"], 60.0)

        marked = self.store.mark_attempt(
            job_id, status="retry", error="занят", updated_at=70.0
        )
        self.assertEqual(marked["attempts"], 2)
        self.assertEqual(marked["status"], "retry")
        self.assertEqual(marked["error"], "занят")

        with_result = self.store.mark_result(
            job_id, "результат", status="done", updated_at=80.0
        )
        self.assertEqual(with_result["result"], "результат")
        self.assertEqual(with_result["status"], "done")
        self.assertEqual(with_result["updated_at"], 80.0)

    def test_recover_stale_and_orphan_running_jobs(self):
        retryable = self.store.create("u1", "долгая", started_at=100.0)
        exhausted = self.store.create(
            "u1", "одна попытка", started_at=110.0, max_attempts=1
        )
        fresh = self.store.create("u1", "свежая", started_at=9000.0)

        # Not stale yet when applying a threshold.
        recovered = self.store.recover_stale(
            now=2000.0, stale_after=3600.0, reason="too old"
        )
        self.assertEqual(recovered, [])

        # Startup recovery without a threshold recovers every running job.
        recovered = self.store.recover_stale(
            now=9500.0, reason="restart cleanup"
        )
        by_id = {job["id"]: job for job in recovered}
        self.assertEqual(set(by_id), {retryable, exhausted, fresh})

        retried = self.store.get(retryable)
        self.assertEqual(retried["status"], "retry")
        self.assertEqual(retried["attempts"], 2)
        self.assertEqual(retried["error"], "restart cleanup")
        self.assertIsNone(retried["finished_at"])
        self.assertEqual(retried["updated_at"], 9500.0)

        failed = self.store.get(exhausted)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["attempts"], 1)
        self.assertEqual(failed["error"], "restart cleanup")
        self.assertEqual(failed["finished_at"], 9500.0)

        # Alias with a stale threshold only touches sufficiently old rows.
        stale_id = self.store.create("u1", "старая", started_at=10.0)
        fresh2 = self.store.create("u1", "новая", started_at=9950.0)
        recovered = self.store.recover_orphans(now=10000.0)
        # Both new running jobs have status running; recover_orphans treats
        # all of them as orphans at startup.
        self.assertEqual(
            {job["id"] for job in recovered}, {stale_id, fresh2}
        )
        timed = self.store.create(
            "u1", "порог", started_at=100.0, max_attempts=1
        )
        self.assertEqual(
            self.store.recover_stale_running(
                now=200.0, stale_after=1000.0
            ),
            [],
        )
        got = self.store.recover_stale_running(
            now=5000.0, stale_after=1000.0, reason="stale threshold"
        )
        self.assertEqual([job["id"] for job in got], [timed])
        self.assertEqual(self.store.get(timed)["status"], "failed")

    def test_purge_old_retention_and_stats(self):
        old_done = self.store.create("u1", "старая", started_at=10.0)
        self.store.finish(old_done, "done", result="ок", finished_at=100.0)
        recent_done = self.store.create("u1", "новая", started_at=900.0)
        self.store.finish(
            recent_done, "failed", error="boom", finished_at=9500.0
        )
        old_running = self.store.create("u1", "в работе", started_at=50.0)
        retry_job = self.store.create("u1", "повтор", started_at=60.0)
        self.store.mark_status(
            retry_job, "retry", error="busy", updated_at=70.0
        )

        removed = self.store.purge_old(older_than_seconds=1000.0, now=10000.0)
        self.assertEqual(removed, 1)
        self.assertIsNone(self.store.get(old_done))
        self.assertIsNotNone(self.store.get(recent_done))
        self.assertIsNotNone(self.store.get(old_running))
        self.assertIsNotNone(self.store.get(retry_job))

        self.assertEqual(self.store.count(), 3)
        self.assertEqual(self.store.count(status="retry"), 1)
        self.assertEqual(self.store.count(user_id="u1"), 3)
        stats = self.store.stats()
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["running"], 1)
        self.assertEqual(stats["retry"], 1)
        self.assertEqual(stats["failed"], 1)
        self.assertEqual(stats["active"], 2)
        self.assertEqual(stats["by_status"]["retry"], 1)

    def test_find_by_id_filters_user_and_list_recent_limit(self):
        first = self.store.create("u1", "первая", started_at=1.0)
        second = self.store.create("u2", "вторая", started_at=2.0)
        self.assertIsNotNone(self.store.find_by_id(first, user_id="u1"))
        self.assertIsNone(self.store.find_by_id(first, user_id="u2"))
        global_recent = self.store.list_recent(limit=1)
        self.assertEqual([job["id"] for job in global_recent], [second])
        self.assertEqual(self.store.get("not-an-id"), None)


class JobServiceDurableTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.db = SqliteDatabase(
            os.path.join(self.tmpdir.name, "jobs.sqlite3")
        )
        self.addCleanup(self.db.close)
        self.store = JobStore(self.db)
        self.settings = Settings()
        self.svc = JobService(self.settings, self.store)

    def test_result_lookup_and_formatting(self):
        job_id = self.svc.start(
            "u1",
            "проверь диск",
            kind="agent",
            session_id="sess-abc",
        )
        self.assertTrue(job_id)
        job = self.svc.lookup_result(job_id, user_id="u1")
        self.assertEqual(job["session_id"], "sess-abc")
        self.assertIsNone(self.svc.lookup_result(job_id, user_id="u2"))
        self.assertEqual(
            self.svc.format_result(job_id, user_id="u2"),
            f"Задача {job_id} не найдена.",
        )

        self.svc.finish(job_id, "done", result="Диск в порядке")
        text = self.svc.format_result(job_id, user_id="u1")
        self.assertIn(f"Задача {job_id}", text)
        self.assertIn("Диск в порядке", text)

        failed_id = self.svc.start("u1", "сломайся", max_attempts=3)
        self.store.mark_status(
            failed_id,
            "failed",
            error="boom",
            attempts=2,
        )
        failed_text = self.svc.format_result(failed_id, user_id="u1")
        self.assertIn("ошибкой", failed_text)
        self.assertIn("попытка 2/3", failed_text)
        self.assertIn("boom", failed_text)

        retry_id = self.svc.start("u1", "повтор", max_attempts=3)
        self.store.mark_status(retry_id, "retry", error="занят", attempts=1)
        retry_text = self.svc.format_result(retry_id, user_id="u1")
        self.assertIn("ожидает повтора", retry_text)
        self.assertIn("занят", retry_text)

        running_id = self.svc.start("u1", "ещё идёт")
        self.assertIn(
            "выполняется", self.svc.format_result(running_id, user_id="u1")
        )
        self.assertEqual(
            self.svc.format_result("bad"), "Задача bad не найдена."
        )
        self.assertEqual(
            self.svc.format_result(""), "Не указан номер задачи."
        )

    def test_status_format_handles_attempts_error_and_session(self):
        job_id = self.svc.start(
            "u1", "проверь диск", kind="agent", session_id="sess-xyz"
        )
        self.store.mark_status(
            job_id,
            "failed",
            error="упал агент",
            attempts=2,
        )
        text = self.svc.format_status("u1")
        self.assertIn("ошибка", text)
        self.assertIn("попытка 2/3", text)
        self.assertIn("сессия sess-xyz", text)
        self.assertIn("упал агент", text)

        retry_id = self.svc.start("u1", "повторная", max_attempts=3)
        self.store.mark_status(retry_id, "retry", error="занят", attempts=1)
        text = self.svc.format_status("u1")
        self.assertIn("ожидает повтора", text)
        self.assertIn("попытка 1/3", text)

    def test_startup_recovery_and_retention_purge(self):
        orphan = self.store.create(
            "u1", "сирота", started_at=100.0, max_attempts=2
        )
        old_done = self.store.create("u1", "старая", started_at=10.0)
        self.store.finish(old_done, "done", result="ок", finished_at=100.0)
        recent_done = self.store.create("u1", "новая", started_at=900.0)
        self.store.finish(
            recent_done, "done", result="ок", finished_at=50000.0
        )

        # Auto recovery on construction when requested.
        svc = JobService(
            self.settings.with_overrides(jobs_retention_days=1),
            self.store,
            recover_on_start=True,
        )
        job = self.store.get(orphan)
        self.assertEqual(job["status"], "retry")
        self.assertEqual(job["attempts"], 2)
        self.assertIn("recovered", job["error"])
        self.assertIsNotNone(self.store.get(old_done))

        removed = svc.purge_old(now=90000.0)
        self.assertEqual(removed, 1)
        self.assertIsNone(self.store.get(old_done))
        self.assertIsNotNone(self.store.get(recent_done))
        self.assertIsNotNone(self.store.get(orphan))
        self.assertEqual(svc.stats()["total"], 2)
        self.assertEqual(svc.count(), 2)

        # Explicit startup alias reports recovered/purged counts.
        another = self.store.create("u1", "ещё сирота", max_attempts=1)
        summary = svc.startup(now=100000.0)
        self.assertEqual(summary["recovered"], 1)
        self.assertEqual(summary["purged"], 0)
        self.assertEqual(self.store.get(another)["status"], "failed")

    def test_start_passes_new_metadata_and_handles_missing_store(self):
        job_id = self.svc.start(
            "u1",
            "метаданные",
            payload={"a": 1},
            kind="agent",
            session_id="s-1",
            max_attempts=5,
        )
        job = self.store.get(job_id)
        self.assertEqual(job["max_attempts"], 5)
        self.assertEqual(job["payload"], '{"a": 1}')
        self.assertTrue(self.svc.mark_result(job_id, "готово"))
        self.assertTrue(self.svc.mark_status(job_id, "done", result="ок"))
        self.assertEqual(self.store.get(job_id)["result"], "ок")

        empty = JobService(self.settings, None)
        self.assertEqual(empty.recover_stale(), [])
        self.assertEqual(empty.purge_old(), 0)
        self.assertEqual(empty.stats(), {})
        self.assertFalse(empty.mark_result("1", "x"))
        self.assertFalse(empty.mark_status("1", "done"))


if __name__ == "__main__":
    unittest.main()
