import os
import tempfile
import unittest

from matrix_alice.config import Settings
from matrix_alice.integrations.storage import JobStore, SqliteDatabase
from matrix_alice.services.jobs import JobService


class JobStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.db = SqliteDatabase(os.path.join(self.tmpdir.name, "jobs.sqlite3"))
        self.addCleanup(self.db.close)
        self.store = JobStore(self.db)

    def test_create_get_finish(self):
        job_id = self.store.create("u1", "проверь диск", started_at=100.0)
        self.assertIsInstance(job_id, int)
        job = self.store.get(job_id)
        self.assertEqual(job["user_id"], "u1")
        self.assertEqual(job["command"], "проверь диск")
        self.assertEqual(job["status"], "running")
        self.assertFalse(job["background"])
        self.assertEqual(job["started_at"], 100.0)
        self.assertIsNone(job["finished_at"])
        self.assertEqual(job["result"], "")
        self.assertEqual(job["error"], "")

        self.store.finish(
            job_id, "done", result="готово", error="", finished_at=120.0
        )
        job = self.store.get(job_id)
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["result"], "готово")
        self.assertEqual(job["finished_at"], 120.0)

    def test_active_and_recent_ordering_and_background_flag(self):
        first = self.store.create("u1", "первая", started_at=1.0)
        second = self.store.create(
            "u1", "вторая", background=True, started_at=2.0
        )
        other = self.store.create("u2", "чужая", started_at=3.0)
        self.assertEqual(
            [job["id"] for job in self.store.list_active("u1")],
            [second, first],
        )
        self.assertEqual(self.store.list_active("u1")[0]["background"], True)
        self.assertEqual(len(self.store.list_active()), 3)

        self.store.finish(first, "failed", error="boom", finished_at=4.0)
        active = self.store.list_active("u1")
        self.assertEqual([job["id"] for job in active], [second])
        recent = self.store.list_recent("u1", limit=1)
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["id"], second)
        all_recent = self.store.list_recent("u1", limit=5)
        self.assertEqual([job["id"] for job in all_recent], [second, first])
        self.assertEqual(self.store.list_recent("u1", limit=0), [])
        self.assertEqual(self.store.get(999), None)
        self.assertNotEqual(other, first)

    def test_finish_defaults_finished_at(self):
        job_id = self.store.create("u1", "задача")
        self.store.finish(job_id, "cancelled")
        job = self.store.get(job_id)
        self.assertEqual(job["status"], "cancelled")
        self.assertIsNotNone(job["finished_at"])


class FakeStore:
    def __init__(self):
        self.jobs = {}
        self.next_id = 1
        self.fail = False
        self.calls = []

    def create(self, user_id, command, background=False, started_at=None):
        if self.fail:
            raise RuntimeError("db down")
        job_id = self.next_id
        self.next_id += 1
        self.jobs[job_id] = {
            "id": job_id,
            "user_id": user_id,
            "command": command,
            "status": "running",
            "background": bool(background),
            "started_at": 0.0,
            "finished_at": None,
            "result": "",
            "error": "",
        }
        return job_id

    def finish(self, job_id, status, result="", error="", finished_at=None):
        if self.fail:
            raise RuntimeError("db down")
        job = self.jobs.get(job_id)
        if job is not None:
            job["status"] = status
            job["result"] = result
            job["error"] = error
            job["finished_at"] = 1.0

    def list_active(self, user_id=None):
        if self.fail:
            raise RuntimeError("db down")
        items = [
            job
            for job in self.jobs.values()
            if job["status"] == "running"
            and (user_id is None or job["user_id"] == user_id)
        ]
        return list(reversed(items))

    def list_recent(self, user_id, limit=5):
        if self.fail:
            raise RuntimeError("db down")
        items = [
            job for job in self.jobs.values() if job["user_id"] == user_id
        ]
        return list(reversed(items))[:limit]


class JobServiceTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings()
        self.store = FakeStore()
        self.svc = JobService(self.settings, self.store)

    def test_start_finish_active_recent(self):
        job_id = self.svc.start("u1", "проверь сервер")
        self.assertEqual(job_id, "1")
        self.assertEqual(self.store.jobs[1]["command"], "проверь сервер")
        bg_id = self.svc.start("u1", "долгая", background=True)
        self.assertEqual(self.store.jobs[2]["background"], True)
        self.assertEqual(len(self.svc.active("u1")), 2)
        self.svc.finish(job_id, "done", result="ок")
        self.assertEqual(self.store.jobs[1]["status"], "done")
        self.assertEqual(len(self.svc.active("u1")), 1)
        self.assertEqual(len(self.svc.recent("u1", limit=1)), 1)
        self.assertNotEqual(bg_id, "")

    def test_store_none_and_errors_are_non_fatal(self):
        empty = JobService(self.settings, None)
        self.assertEqual(empty.start("u1", "x"), "")
        empty.finish("1", "done")
        self.assertEqual(empty.active("u1"), [])
        self.assertEqual(empty.recent("u1"), [])
        self.assertEqual(empty.format_status("u1"), "Сейчас ничего не выполняется.")

        self.store.fail = True
        self.assertEqual(self.svc.start("u1", "x"), "")
        self.svc.finish("1", "done")
        self.assertEqual(self.svc.active("u1"), [])
        self.assertEqual(self.svc.recent("u1"), [])
        self.assertEqual(
            self.svc.format_status("u1"), "Сейчас ничего не выполняется."
        )
        self.svc.finish("not-an-int", "done")

    def test_format_status_busy_progress_and_command(self):
        text = self.svc.format_status(
            "u1", busy=True, progress="Проверяю диск.", command="проверь"
        )
        self.assertIn("Проверяю диск.", text)
        text = self.svc.format_status(
            "u1", busy=True, progress="", command="проверь сервер"
        )
        self.assertIn("проверь сервер", text)
        text = self.svc.format_status("u1", busy=True)
        self.assertIn("Выполняю задачу", text)

    def test_format_status_lists_active_and_recent_with_background(self):
        self.svc.start("u1", "проверь диск")
        self.svc.start("u1", "долгая задача", background=True)
        text = self.svc.format_status("u1")
        self.assertIn("В работе:", text)
        self.assertIn("проверь диск", text)
        self.assertIn("долгая задача — в фоне", text)

        self.svc.finish("1", "done", result="ок")
        self.svc.finish("2", "cancelled")
        text = self.svc.format_status("u1")
        self.assertIn("Последние задачи:", text)
        self.assertIn("проверь диск — готово", text)
        self.assertIn("долгая задача — отменено", text)
        self.assertNotIn("долгая задача — в фоне", text)

    def test_finished_background_job_shows_final_status(self):
        job = self.svc.start("u1", "долгая задача", background=True)
        self.assertIn("долгая задача — в фоне", self.svc.format_status("u1"))

        self.svc.finish(job, "done", result="итог")
        text = self.svc.format_status("u1")
        self.assertIn("долгая задача — готово", text)
        self.assertNotIn("долгая задача — в фоне", text)

        failed = self.svc.start("u1", "упавшая задача", background=True)
        self.svc.finish(failed, "failed", error="boom")
        text = self.svc.format_status("u1")
        self.assertIn("упавшая задача — ошибка", text)
        self.assertIn("ошибка: boom", text)

    def test_format_status_limits_lists_to_three(self):
        for index in range(5):
            self.svc.start("u1", f"задача {index}")
        text = self.svc.format_status("u1")
        self.assertEqual(text.count("задача"), 3)


if __name__ == "__main__":
    unittest.main()
