import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from matrix_alice.config import Settings
from matrix_alice.core.identity import parse_identity_command
from matrix_alice.core.preferences import (
    UserPreferences,
    canonical_timezone_name,
    describe,
    is_timezone_show_command,
    parse_preference_command,
    parse_timezone_command,
    timezone_from_name,
)
from matrix_alice.integrations.storage.identity_store import IdentityStore
from matrix_alice.integrations.storage.preferences_store import PreferencesStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.identity import LinkService
from matrix_alice.services.preferences import PreferenceService


class TimezoneParsingTests(unittest.TestCase):
    def test_canonical_timezone_names(self):
        self.assertEqual(
            canonical_timezone_name("Europe/Moscow"), "Europe/Moscow"
        )
        self.assertEqual(
            canonical_timezone_name("europe/moscow"), "Europe/Moscow"
        )
        self.assertEqual(
            canonical_timezone_name("Europe Moscow"), "Europe/Moscow"
        )
        self.assertEqual(canonical_timezone_name(" UTC "), "UTC")
        self.assertEqual(canonical_timezone_name("мск"), "Europe/Moscow")
        self.assertEqual(canonical_timezone_name("UTC+3"), "UTC+03:00")
        self.assertIsNone(canonical_timezone_name("Mars/Olympus"))
        self.assertIsNone(canonical_timezone_name(""))

    def test_timezone_from_name(self):
        tz = timezone_from_name("Europe/Moscow")
        self.assertIsInstance(tz, ZoneInfo)
        self.assertEqual(tz.key, "Europe/Moscow")
        self.assertEqual(
            tz.utcoffset(datetime(2026, 1, 1)), timedelta(hours=3)
        )

        utc = timezone_from_name("UTC")
        self.assertIsNotNone(utc)
        self.assertEqual(utc.utcoffset(datetime(2026, 1, 1)), timedelta(0))

        fixed = timezone_from_name("UTC+3")
        self.assertEqual(
            fixed.utcoffset(datetime(2026, 1, 1)), timedelta(hours=3)
        )
        self.assertIsNone(timezone_from_name("Not/AZone"))

    def test_parse_timezone_preference_commands(self):
        self.assertEqual(
            parse_preference_command("Часовой пояс Europe/Moscow"),
            {"timezone": "Europe/Moscow"},
        )
        self.assertEqual(
            parse_preference_command(
                "Часовой пояс: Europe/Moscow",
                "часовой пояс europe moscow",
            ),
            {"timezone": "Europe/Moscow"},
        )
        self.assertEqual(
            parse_preference_command("Поставь часовой пояс UTC"),
            {"timezone": "UTC"},
        )
        self.assertEqual(
            parse_preference_command("часовой пояс Europe/Moscow"),
            {"timezone": "Europe/Moscow"},
        )
        self.assertEqual(
            parse_preference_command("Сбрось часовой пояс"),
            {"timezone": ""},
        )
        self.assertEqual(
            parse_preference_command("часовой пояс сбрось"),
            {"timezone": ""},
        )
        self.assertIsNone(
            parse_preference_command("часовой пояс Mars/Olympus")
        )
        # Existing preference commands still work.
        self.assertEqual(
            parse_preference_command("коротко"), {"response_style": "short"}
        )

    def test_show_command_helpers(self):
        for phrase in (
            "Часовой пояс покажи",
            "покажи часовой пояс",
            "Какой у меня часовой пояс?",
            "часовой пояс",
        ):
            self.assertTrue(is_timezone_show_command(phrase), phrase)
        self.assertFalse(is_timezone_show_command("часовой пояс UTC"))
        self.assertEqual(
            parse_timezone_command("покажи часовой пояс"),
            {"action": "show"},
        )
        self.assertEqual(
            parse_timezone_command("часовой пояс сбрось"),
            {"action": "reset"},
        )
        self.assertEqual(
            parse_timezone_command("часовой пояс UTC"),
            {"action": "set", "timezone": "UTC"},
        )

    def test_describe_includes_timezone_only_when_set(self):
        default = describe(UserPreferences())
        self.assertNotIn("часовой пояс", default)
        text = describe(UserPreferences(timezone="Europe/Moscow"))
        self.assertIn("Europe/Moscow", text)


class PreferencesStoreTimezoneTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.addCleanup(self.db.close)

    def test_roundtrip_and_default(self):
        store = PreferencesStore(self.db)
        self.assertEqual(store.get("missing").timezone, "")
        updated = store.update("u1", timezone="Europe/Moscow", quiet=True)
        self.assertEqual(updated.timezone, "Europe/Moscow")
        self.assertEqual(store.get("u1").timezone, "Europe/Moscow")
        cleared = store.update("u1", timezone="")
        self.assertEqual(cleared.timezone, "")
        self.assertTrue(cleared.quiet)

    def test_old_schema_migration_adds_timezone(self):
        self.db.executescript(
            """
            CREATE TABLE preferences (
                user_id TEXT PRIMARY KEY,
                response_style TEXT NOT NULL DEFAULT 'normal',
                avoid_tech INTEGER NOT NULL DEFAULT 0,
                prefer_telegram INTEGER NOT NULL DEFAULT 0,
                quiet INTEGER NOT NULL DEFAULT 0,
                quiet_start TEXT NOT NULL DEFAULT '',
                quiet_end TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL
            );
            """
        )
        self.db.execute(
            "INSERT INTO preferences "
            "(user_id, response_style, updated_at) VALUES (?, ?, ?)",
            ("old", "short", 1.0),
        )
        store = PreferencesStore(self.db)
        old = store.get("old")
        self.assertEqual(old.response_style, "short")
        self.assertEqual(old.timezone, "")
        updated = store.update("old", timezone="UTC")
        self.assertEqual(updated.timezone, "UTC")
        self.assertEqual(store.get("old").timezone, "UTC")
        # Re-initializing stays safe/idempotent.
        self.assertEqual(
            PreferencesStore(self.db).get("old").timezone, "UTC"
        )


class PreferenceServiceTimezoneTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.addCleanup(self.db.close)
        self.store = PreferencesStore(self.db)
        self.settings = Settings(user_timezone="Europe/Moscow")
        self.service = PreferenceService(self.settings, self.store)

    def test_handle_set_show_reset_timezone(self):
        reply = self.service.handle(
            "Часовой пояс UTC",
            "часовой пояс utc",
            "u1",
        )
        self.assertIsNotNone(reply)
        self.assertIn("UTC", reply.text)
        self.assertEqual(self.store.get("u1").timezone, "UTC")
        tz = self.service.resolve_timezone("u1")
        self.assertEqual(tz.utcoffset(datetime(2026, 1, 1)), timedelta(0))

        show = self.service.handle(
            "Часовой пояс покажи", "часовой пояс покажи", "u1"
        )
        self.assertIn("UTC", show.text)

        reply = self.service.handle(
            "Поставь часовой пояс Europe/Moscow",
            "поставь часовой пояс europe moscow",
            "u1",
        )
        self.assertIn("Europe/Moscow", reply.text)
        self.assertEqual(
            self.service.resolve_timezone("u1").key, "Europe/Moscow"
        )

        reset = self.service.handle(
            "Сбрось часовой пояс", "сбрось часовой пояс", "u1"
        )
        self.assertIn("Сбросил", reset.text)
        self.assertEqual(self.store.get("u1").timezone, "")
        self.assertEqual(
            self.service.resolve_timezone_name("u1"), "Europe/Moscow"
        )

    def test_invalid_timezone_command_is_not_handled(self):
        self.assertIsNone(
            self.service.handle(
                "Часовой пояс Mars/Olympus",
                "часовой пояс mars olympus",
                "u1",
            )
        )
        self.assertEqual(self.store.get("u1").timezone, "")

    def test_resolution_fallback_chain(self):
        # No user preference: settings default.
        self.assertEqual(
            self.service.resolve_timezone_name("u"), "Europe/Moscow"
        )
        self.assertEqual(
            self.service.resolve_timezone("u").key, "Europe/Moscow"
        )
        # Explicit fallback wins over settings when user has no preference.
        self.assertEqual(
            self.service.resolve_timezone_name("u", fallback="Asia/Tokyo"),
            "Asia/Tokyo",
        )
        self.assertEqual(
            self.service.resolve_timezone(
                "u", fallback=timezone.utc
            ).utcoffset(datetime(2026, 1, 1)),
            timedelta(0),
        )
        # Invalid stored preference falls back safely.
        self.store.update("u", timezone="Bad/Zone")
        self.assertEqual(
            self.service.resolve_timezone_name("u", fallback="Asia/Tokyo"),
            "Asia/Tokyo",
        )
        self.assertEqual(
            self.service.resolve_timezone_name("u"), "Europe/Moscow"
        )
        # Invalid fallback and settings degrade to UTC.
        disabled_or_bad = PreferenceService(
            Settings(user_timezone="Bad/Zone"), self.store
        )
        self.assertEqual(
            disabled_or_bad.resolve_timezone_name(
                "u", fallback="Also/Bad"
            ),
            "UTC",
        )

    def test_update_validates_timezone_and_keeps_other_fields(self):
        self.service.update("u1", timezone="Europe/Moscow", quiet=True)
        prefs = self.service.update("u1", timezone="Bad/Zone")
        self.assertEqual(prefs.timezone, "Europe/Moscow")
        self.assertTrue(prefs.quiet)

    def test_per_user_timezone_for_quiet_hours(self):
        self.service.update(
            "msk", quiet_start="23:00", quiet_end="08:00", timezone="Europe/Moscow"
        )
        self.service.update(
            "utc", quiet_start="23:00", quiet_end="08:00", timezone="UTC"
        )
        instant = datetime(2026, 1, 1, 20, 30, tzinfo=timezone.utc)
        self.assertTrue(self.service.is_quiet("msk", now=instant))
        self.assertFalse(self.service.is_quiet("utc", now=instant))

    def test_identity_canonicalization_hook(self):
        identity_store = IdentityStore(self.db)
        link_service = LinkService(identity_store, self.settings)
        service = PreferenceService(
            self.settings, self.store, identity=link_service
        )
        code = link_service.create_code("yandex-main")
        self.assertTrue(link_service.link_identity("tg:55", code).ok)

        service.update("yandex-main", timezone="UTC")
        self.assertEqual(
            service.resolve_timezone_name("tg:55"), "UTC"
        )
        # Show command from the linked Telegram id uses canonical prefs.
        reply = service.handle(
            "мой часовой пояс", "мой часовой пояс", "tg:55"
        )
        self.assertIn("UTC", reply.text)


if __name__ == "__main__":
    unittest.main()
