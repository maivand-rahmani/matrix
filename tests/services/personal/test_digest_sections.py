import os
import tempfile
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from matrix_alice.config import Settings
from matrix_alice.integrations.storage.personal_store import PersonalStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.personal.digest import DigestService

TZ = "Europe/Moscow"
NOW = datetime(2026, 12, 29, 19, 0, tzinfo=ZoneInfo(TZ)).timestamp()
USER = "u1"


class FakeMonitor:
    def __init__(self, active=None, recent=None):
        self.active = active or []
        self.recent = recent or []

    def snapshot(self):
        return self.active, self.recent, {s.get("id") for s in self.active}


class FakeJobs:
    def __init__(self, active=None, recent=None):
        self._active = active or []
        self._recent = recent or []

    def active(self, uid):
        return list(self._active)

    def recent(self, uid, limit=30):
        return list(self._recent)[:limit]


class FakeAlerts:
    def __init__(self, count):
        self.count = count

    def status(self):
        return {"active_count": self.count}


class FakePrefs:
    def __init__(self, tz):
        self.tz = tz

    def resolve_timezone_name(self, user_id, fallback=None):
        return self.tz


class FakeIdentity:
    def resolve(self, user_id):
        return {"ya-1": "tg:1"}.get(user_id, user_id)


class DigestSectionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = SqliteDatabase(os.path.join(self.tmp.name, "d.sqlite3"))
        self.addCleanup(self.db.close)
        self.store = PersonalStore(self.db)
        self.settings = Settings(
            user_timezone=TZ,
            telegram_digest_sections="server,work,jobs,personal",
        )

    def svc(self, **kwargs):
        return DigestService(self.store, self.settings, **kwargs)

    def test_work_jobs_server_and_alert_sections(self):
        today_start = datetime(2026, 12, 29, 0, 0, tzinfo=ZoneInfo(TZ)).timestamp()
        monitor = FakeMonitor(
            active=[
                {"id": "s1", "title": "Задача A"},
                {"id": "s2", "title": "Задача B"},
                {"id": "s3", "title": "Задача C"},
            ],
            recent=[
                {
                    "id": "s4",
                    "outcome": "succeeded",
                    "time": {"updated": today_start + 3600},
                },
                {
                    "id": "s5",
                    "outcome": "failed",
                    "time": {"updated": today_start + 7200},
                },
                {
                    "id": "s6",
                    "outcome": "succeeded",
                    "time": {"updated": today_start - 3600},
                },
            ],
        )
        jobs = FakeJobs(
            active=[{"id": "j1"}],
            recent=[
                {"id": "j2", "status": "done", "finished_at": today_start + 100},
                {"id": "j3", "status": "failed", "updated_at": today_start + 200},
                {"id": "j4", "status": "done", "finished_at": today_start - 100},
            ],
        )
        svc = self.svc(
            health_provider=lambda: {"disk_percent": 40, "mem_percent": 50},
            work_monitor=monitor,
            jobs=jobs,
            alerts=FakeAlerts(2),
        )
        text = svc.build(USER, "evening", now=NOW)
        self.assertIn("В работе OpenCode: Задача A; Задача B", text)
        self.assertIn("и ещё 1", text)
        self.assertIn("Завершено работ: 1, с ошибками: 1.", text)
        self.assertIn(
            "Фоновых задач в работе: 1, за день выполнено 1, с ошибками 1.",
            text,
        )
        self.assertIn("Состояние сервера: диск 40%, память 50%.", text)
        self.assertIn("Активных алертов: 2.", text)
        self.assertLessEqual(len(text), 800)

    def test_evening_without_active_jobs_reports_done(self):
        today_start = datetime(2026, 12, 29, 0, 0, tzinfo=ZoneInfo(TZ)).timestamp()
        svc = self.svc(
            jobs=FakeJobs(
                active=[],
                recent=[
                    {"id": "j1", "status": "succeeded", "finished_at": today_start + 100},
                    {"id": "j2", "status": "error", "finished_at": today_start + 200},
                ],
            )
        )
        text = svc.build(USER, "evening", now=NOW)
        self.assertIn("Фоновые задачи за день: выполнено 1, с ошибками 1.", text)

        morning = svc.build(USER, "morning", now=NOW - 12 * 3600)
        self.assertNotIn("Фоновые задачи за день", morning)

    def test_sections_filter_and_broken_dependencies(self):
        self.settings = Settings(
            user_timezone=TZ, telegram_digest_sections="personal"
        )
        svc = self.svc(
            health_provider=lambda: "диск 99%",
            work_monitor=FakeMonitor(active=[{"title": "A"}]),
            jobs=FakeJobs(active=[{"id": "j1"}]),
            alerts=FakeAlerts(3),
        )
        text = svc.build(USER, "morning", now=NOW)
        self.assertNotIn("OpenCode", text)
        self.assertNotIn("Фоновых задач", text)
        self.assertNotIn("Состояние сервера", text)
        self.assertNotIn("алертов", text)

        self.settings = Settings(
            user_timezone=TZ, telegram_digest_sections="server"
        )

        class Broken:
            def snapshot(self):
                raise RuntimeError("boom")

        class BrokenJobs:
            def active(self, uid):
                raise RuntimeError("boom")

            def recent(self, uid, limit=30):
                raise RuntimeError("boom")

        svc = self.svc(
            health_provider=lambda: (_ for _ in ()).throw(RuntimeError("x")),
            work_monitor=Broken(),
            jobs=BrokenJobs(),
            alerts=FakeAlerts(0),
        )
        text = svc.build(USER, "morning", now=NOW)
        self.assertIn("Доброе утро", text)
        self.assertNotIn("Состояние сервера", text)
        self.assertNotIn("алертов", text)

    def test_preferences_timezone_identity_and_truncation(self):
        svc = self.svc(preferences=FakePrefs("UTC"), identity=FakeIdentity())
        self.assertEqual(svc.tz_name_for("ya-1"), "UTC")
        self.assertEqual(svc.resolve_timezone("ya-1").key, "UTC")
        self.assertEqual(svc._uid("ya-1"), "tg:1")
        # User data is read from the canonical id.
        self.store.add_todo("tg:1", "Каноническая задача")
        self.assertIn(
            "Каноническая задача",
            svc.build("ya-1", "morning", now=NOW),
        )
        for index in range(5):
            self.store.add_todo(USER, ("Очень длинная задача " + str(index)) * 20)
        text = self.svc().build(USER, "morning", now=NOW)
        self.assertLessEqual(len(text), 800)
        self.assertTrue(text.endswith("..."))


if __name__ == "__main__":
    unittest.main()
