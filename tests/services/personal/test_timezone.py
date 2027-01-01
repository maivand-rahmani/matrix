import os
import tempfile
import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from matrix_alice.config import Settings
from matrix_alice.integrations.storage.identity_store import IdentityStore
from matrix_alice.integrations.storage.personal_store import PersonalStore
from matrix_alice.integrations.storage.preferences_store import PreferencesStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.identity import LinkService
from matrix_alice.services.personal.digest import DigestService
from matrix_alice.services.personal.personal import PersonalService
from matrix_alice.services.preferences import PreferenceService

MSK = "Europe/Moscow"


def ts(year, month, day, hour, minute=0, tz=MSK):
    return datetime(
        year, month, day, hour, minute, tzinfo=ZoneInfo(tz)
    ).timestamp()


class PersonalTimezoneTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.db = SqliteDatabase(os.path.join(self.tmpdir.name, "tz.sqlite3"))
        self.addCleanup(self.db.close)
        self.personal_store = PersonalStore(self.db)
        self.pref_store = PreferencesStore(self.db)
        self.settings = Settings(user_timezone="UTC")
        self.prefs = PreferenceService(self.settings, self.pref_store)
        self.now = ts(2026, 12, 29, 10, 0, tz=MSK)
        self.svc = PersonalService(
            self.personal_store,
            self.settings,
            now_fn=lambda: self.now,
            preferences=self.prefs,
        )

    def test_reminders_and_events_use_per_user_timezone(self):
        self.prefs.update("u_msk", timezone=MSK)
        self.prefs.update("u_utc", timezone="UTC")

        self.svc.handle("напомни завтра в 9 позвонить маме", "u_msk")
        self.svc.handle("напомни завтра в 9 позвонить маме", "u_utc")

        reminders = {
            "msk": self.personal_store.list_reminders("u_msk")[0],
            "utc": self.personal_store.list_reminders("u_utc")[0],
        }
        self.assertAlmostEqual(
            reminders["msk"]["next_run_at"], ts(2026, 12, 30, 9, 0, tz=MSK)
        )
        self.assertAlmostEqual(
            reminders["utc"]["next_run_at"], ts(2026, 12, 30, 9, 0, tz="UTC")
        )

        self.svc.handle("добавь встречу завтра в 15:00 с врачом", "u_msk")
        self.svc.handle("добавь встречу завтра в 15:00 с врачом", "u_utc")
        events = self.personal_store.list_events(
            "u_msk", ts(2026, 12, 29, 0, 0, tz="UTC"), ts(2027, 1, 5, 0, 0, tz="UTC")
        )
        self.assertEqual(len(events), 1)
        self.assertAlmostEqual(
            events[0]["start_at"], ts(2026, 12, 30, 15, 0, tz=MSK)
        )
        utc_events = self.personal_store.list_events(
            "u_utc", ts(2026, 12, 29, 0, 0, tz="UTC"), ts(2027, 1, 5, 0, 0, tz="UTC")
        )
        self.assertAlmostEqual(
            utc_events[0]["start_at"], ts(2026, 12, 30, 15, 0, tz="UTC")
        )

        self.assertEqual(
            self.svc.tz_name_for("u_msk"), MSK
        )
        self.assertEqual(
            self.svc.resolve_timezone("u_msk").key, MSK
        )

    def test_invalid_user_timezone_falls_back_to_settings(self):
        self.pref_store.update("u_bad", timezone="Bad/Zone")
        self.assertEqual(self.svc.tz_name_for("u_bad"), "UTC")
        self.assertEqual(
            self.svc.resolve_timezone("u_bad").utcoffset(
                datetime(2026, 1, 1)
            ),
            self.svc.resolve_timezone("u_missing").utcoffset(
                datetime(2026, 1, 1)
            ),
        )

    def test_identity_canonicalization_shares_data_and_timezone(self):
        identity_store = IdentityStore(self.db)
        links = LinkService(identity_store, self.settings)
        code = links.create_code("yandex-main")
        self.assertTrue(links.link_identity("tg:77", code).ok)
        prefs = PreferenceService(
            self.settings, self.pref_store, identity=links
        )
        svc = PersonalService(
            self.personal_store,
            self.settings,
            now_fn=lambda: self.now,
            preferences=prefs,
            identity=links,
        )
        prefs.update("yandex-main", timezone=MSK)

        svc.handle("добавь в список купить хлеб", "tg:77")
        self.assertEqual(
            [todo["text"] for todo in self.personal_store.list_todos("yandex-main")],
            ["купить хлеб"],
        )

        svc.handle("напомни завтра в 9 позвонить", "tg:77")
        reminders = self.personal_store.list_reminders("yandex-main")
        self.assertEqual(len(reminders), 1)
        self.assertAlmostEqual(
            reminders[0]["next_run_at"], ts(2026, 12, 30, 9, 0, tz=MSK)
        )
        self.assertIn(
            "купить хлеб", svc.handle("что в списке", "yandex-main").text
        )

        svc.save_named_session("tg:77", "работа", "sess-1")
        self.assertEqual(
            svc.find_named_session("yandex-main", "работа")["session_id"],
            "sess-1",
        )


class DigestTimezoneTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.db = SqliteDatabase(os.path.join(self.tmpdir.name, "digest_tz.sqlite3"))
        self.addCleanup(self.db.close)
        self.personal_store = PersonalStore(self.db)
        self.pref_store = PreferencesStore(self.db)
        self.settings = Settings(user_timezone="UTC")
        self.prefs = PreferenceService(self.settings, self.pref_store)
        self.svc = DigestService(
            self.personal_store, self.settings, preferences=self.prefs
        )

    def test_day_boundary_and_greeting_use_user_timezone(self):
        self.prefs.update("u_msk", timezone=MSK)
        self.prefs.update("u_utc", timezone="UTC")
        # 2026-12-29 22:30 UTC == 2026-12-30 01:30 Moscow.
        instant = datetime(2026, 12, 29, 22, 30, tzinfo=timezone.utc).timestamp()

        msk_text = self.svc.build("u_msk", "morning", now=instant)
        self.assertIn("30 декабря", msk_text)
        self.assertIn("среда", msk_text)
        utc_text = self.svc.build("u_utc", "morning", now=instant)
        self.assertIn("29 декабря", utc_text)
        self.assertIn("вторник", utc_text)

        self.personal_store.add_event(
            "u_msk",
            "ночная встреча",
            datetime(
                2026, 12, 30, 2, 0, tzinfo=ZoneInfo(MSK)
            ).timestamp(),
        )
        msk_with_event = self.svc.build("u_msk", "morning", now=instant)
        self.assertIn("02:00 — ночная встреча", msk_with_event)

        self.assertEqual(self.svc.tz_name_for("u_msk"), MSK)
        self.assertEqual(self.svc.resolve_timezone("u_msk").key, MSK)

    def test_invalid_timezone_falls_back(self):
        self.pref_store.update("u_bad", timezone="Bad/Zone")
        instant = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc).timestamp()
        text = self.svc.build("u_bad", "morning", now=instant)
        self.assertIn("29 декабря", text)


if __name__ == "__main__":
    unittest.main()
