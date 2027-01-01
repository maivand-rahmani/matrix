import os
import tempfile
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from matrix_alice.config import Settings
from matrix_alice.integrations.storage.personal_store import PersonalStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.personal.digest import DigestService, format_health

TZ = "Europe/Moscow"
NOW_DT = datetime(2026, 12, 29, 10, 0, tzinfo=ZoneInfo(TZ))
NOW = NOW_DT.timestamp()
USER = "u1"


def ts(year, month, day, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(TZ)).timestamp()


class DigestTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.db = SqliteDatabase(os.path.join(self.tmpdir.name, "digest.sqlite3"))
        self.addCleanup(self.db.close)
        self.store = PersonalStore(self.db)
        self.settings = Settings(user_timezone=TZ)
        self.svc = DigestService(self.store, self.settings)

    def test_empty_day_greeting_and_no_plans(self):
        text = self.svc.build(USER, "morning", now=NOW)
        self.assertIn("Доброе утро", text)
        self.assertIn("вторник", text)
        self.assertIn("29 декабря", text)
        self.assertIn("На сегодня особых планов и напоминаний нет", text)

        evening = self.svc.build(USER, "evening", now=NOW)
        self.assertIn("Добрый вечер", evening)

    def test_includes_todos_reminders_events(self):
        self.store.add_todo(USER, "купить хлеб")
        self.store.add_todo(USER, "позвонить маме")
        self.store.add_reminder(USER, "выключить свет", "once", NOW + 3600)
        self.store.add_event(USER, "встреча", ts(2026, 12, 29, 15, 0))
        text = self.svc.build(USER, "morning", now=NOW)
        self.assertIn("В списке дел: купить хлеб; позвонить маме.", text)
        self.assertIn("Напоминание: выключить свет в 11:00.", text)
        self.assertIn("Сегодня в календаре: 15:00 — встреча.", text)

    def test_health_provider_line(self):
        svc = DigestService(
            self.store,
            self.settings,
            health_provider=lambda: "диск занят на 40%",
        )
        text = svc.build(USER, "morning", now=NOW)
        self.assertIn("Состояние сервера: диск занят на 40%.", text)

        def broken():
            raise RuntimeError("boom")

        broken_svc = DigestService(
            self.store, self.settings, health_provider=broken
        )
        self.assertNotIn("Состояние сервера", broken_svc.build(USER, "morning", now=NOW))

    def test_format_health_variants(self):
        self.assertEqual(format_health(None), "")
        self.assertEqual(format_health("Ок"), "Ок")
        self.assertEqual(
            format_health({"disk_percent": 40, "mem_percent": 55}),
            "диск 40%, память 55%",
        )
        self.assertEqual(
            format_health({"summary": " всё хорошо "}), "всё хорошо"
        )
        self.assertEqual(format_health({"load": 1}), "load: 1")
        self.assertEqual(format_health([{"disk": "40%"}, None]), "40%")


if __name__ == "__main__":
    unittest.main()
