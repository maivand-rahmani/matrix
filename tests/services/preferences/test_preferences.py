import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from matrix_alice.config import Settings
from matrix_alice.core.dialogue.models import SpokenReply
from matrix_alice.core.preferences import (
    UserPreferences,
    describe,
    is_quiet_now,
    normalize_command,
    parse_preference_command,
    style_instruction,
)
from matrix_alice.integrations.storage.preferences_store import PreferencesStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.preferences import PreferenceService


class PreferenceParsingTests(unittest.TestCase):
    def test_normalize_command(self):
        self.assertEqual(normalize_command("  Тихие часы: с 23:30! "), "тихие часы с 23 30")
        self.assertEqual(normalize_command("Отвечай развёрнуто"), "отвечай развернуто")
        self.assertEqual(normalize_command(""), "")

    def test_style_short(self):
        for phrase in (
            "коротко",
            "Отвечай коротко!",
            "покороче",
            "говори коротко",
            "отвечай кратко",
        ):
            self.assertEqual(
                parse_preference_command(phrase),
                {"response_style": "short"},
                phrase,
            )

    def test_style_detailed(self):
        for phrase in (
            "подробно",
            "отвечай подробно",
            "поподробнее",
            "говори подробно",
            "Отвечай развёрнуто",
        ):
            self.assertEqual(
                parse_preference_command(phrase),
                {"response_style": "detailed"},
                phrase,
            )

    def test_exact_podrobnee_is_not_a_style_command(self):
        self.assertIsNone(parse_preference_command("подробнее"))
        self.assertIsNone(parse_preference_command("Подробнее!"))
        self.assertIsNone(parse_preference_command("Расскажи подробнее"))
        self.assertEqual(
            parse_preference_command("подробнее", "подробнее"), None
        )

    def test_style_normal(self):
        self.assertEqual(
            parse_preference_command("отвечай обычно"),
            {"response_style": "normal"},
        )
        self.assertEqual(
            parse_preference_command("Обычный стиль."),
            {"response_style": "normal"},
        )

    def test_plain_language_commands(self):
        for phrase in (
            "без технических деталей",
            "простыми словами",
            "без терминов",
        ):
            self.assertEqual(
                parse_preference_command(phrase),
                {"avoid_tech": True},
                phrase,
            )
        for phrase in (
            "с деталями",
            "с техническими деталями",
            "можно с терминами",
        ):
            self.assertEqual(
                parse_preference_command(phrase),
                {"avoid_tech": False},
                phrase,
            )

    def test_telegram_commands(self):
        for phrase in (
            "пиши в телеграм",
            "Отвечай в телеграм!",
            "переключи на телеграм",
            "Отвечай в Telegram!",
        ):
            self.assertEqual(
                parse_preference_command(phrase),
                {"prefer_telegram": True},
                phrase,
            )
        for phrase in (
            "отвечай голосом",
            "не пиши в телеграм",
            "верни голос",
        ):
            self.assertEqual(
                parse_preference_command(phrase),
                {"prefer_telegram": False},
                phrase,
            )

    def test_quiet_commands(self):
        for phrase in ("тихий режим", "помолчи", "без звука"):
            self.assertEqual(
                parse_preference_command(phrase), {"quiet": True}, phrase
            )
        for phrase in ("включи звук", "говори вслух", "можно говорить"):
            self.assertEqual(
                parse_preference_command(phrase), {"quiet": False}, phrase
            )

    def test_quiet_hours_commands(self):
        self.assertEqual(
            parse_preference_command("Тихие часы с 23 до 8"),
            {"quiet_start": "23:00", "quiet_end": "08:00"},
        )
        self.assertEqual(
            parse_preference_command("тихие часы с 23:30 до 7:00"),
            {"quiet_start": "23:30", "quiet_end": "07:00"},
        )
        # Explicit normalized text from upstream (colons already stripped).
        self.assertEqual(
            parse_preference_command(
                "Тихие часы с 9:00 до 17:00",
                "тихие часы с 9 00 до 17 00",
            ),
            {"quiet_start": "09:00", "quiet_end": "17:00"},
        )
        self.assertEqual(
            parse_preference_command("выключи тихие часы"),
            {"quiet_start": "", "quiet_end": ""},
        )

    def test_quiet_hours_invalid_returns_none(self):
        for phrase in (
            "тихие часы с 24 до 8",
            "тихие часы с 23:60 до 8",
            "тихие часы с 23 до 25",
            "тихие часы с 23",
            "тихие часы с 23:30 до 7:99",
        ):
            self.assertIsNone(parse_preference_command(phrase), phrase)

    def test_non_commands_return_none(self):
        for phrase in ("", "привет", "что там с диском", "какая погода"):
            self.assertIsNone(parse_preference_command(phrase), phrase)
        self.assertIsNone(parse_preference_command("", ""))

    def test_parsed_updates_are_independent_dicts(self):
        first = parse_preference_command("коротко")
        first["response_style"] = "detailed"
        self.assertEqual(
            parse_preference_command("коротко"),
            {"response_style": "short"},
        )


class QuietHoursTests(unittest.TestCase):
    def test_quiet_flag_always_true(self):
        prefs = UserPreferences(quiet=True)
        self.assertTrue(is_quiet_now(prefs, datetime(2026, 1, 1, 12, 0)))

    def test_overnight_range(self):
        prefs = UserPreferences(quiet_start="23:00", quiet_end="08:00")
        self.assertTrue(is_quiet_now(prefs, datetime(2026, 1, 1, 23, 30)))
        self.assertTrue(is_quiet_now(prefs, datetime(2026, 1, 1, 7, 59)))
        self.assertTrue(is_quiet_now(prefs, datetime(2026, 1, 1, 0, 0)))
        self.assertFalse(is_quiet_now(prefs, datetime(2026, 1, 1, 8, 0)))
        self.assertFalse(is_quiet_now(prefs, datetime(2026, 1, 1, 22, 59)))

    def test_day_range(self):
        prefs = UserPreferences(quiet_start="09:00", quiet_end="18:00")
        self.assertTrue(is_quiet_now(prefs, datetime(2026, 1, 1, 9, 0)))
        self.assertTrue(is_quiet_now(prefs, datetime(2026, 1, 1, 12, 30)))
        self.assertFalse(is_quiet_now(prefs, datetime(2026, 1, 1, 18, 0)))
        self.assertFalse(is_quiet_now(prefs, datetime(2026, 1, 1, 8, 59)))

    def test_defaults_and_invalid_values_are_not_quiet(self):
        now = datetime(2026, 1, 1, 23, 30)
        self.assertFalse(is_quiet_now(UserPreferences(), now))
        self.assertFalse(
            is_quiet_now(
                UserPreferences(quiet_start="bad", quiet_end="08:00"), now
            )
        )
        self.assertFalse(
            is_quiet_now(
                UserPreferences(quiet_start="23:00", quiet_end="99:00"), now
            )
        )


class StyleInstructionTests(unittest.TestCase):
    AVOID_TECH = (
        "Говори простыми словами, без технических терминов, имён и чисел, "
        "если пользователь не просил."
    )

    def test_defaults_empty(self):
        self.assertEqual(style_instruction(UserPreferences()), "")

    def test_short(self):
        self.assertEqual(
            style_instruction(UserPreferences(response_style="short")),
            "Стиль ответа: коротко, 1–2 предложения.",
        )

    def test_detailed(self):
        self.assertEqual(
            style_instruction(UserPreferences(response_style="detailed")),
            "Стиль ответа: подробно, но по делу.",
        )

    def test_avoid_tech_and_combination(self):
        self.assertEqual(
            style_instruction(UserPreferences(avoid_tech=True)),
            self.AVOID_TECH,
        )
        self.assertEqual(
            style_instruction(
                UserPreferences(response_style="short", avoid_tech=True)
            ),
            "Стиль ответа: коротко, 1–2 предложения. " + self.AVOID_TECH,
        )

    def test_describe(self):
        default = describe(UserPreferences())
        self.assertIn("обычно", default)
        self.assertIn("тихие часы выключены", default)

        prefs = UserPreferences(
            response_style="short",
            avoid_tech=True,
            prefer_telegram=True,
            quiet=True,
        )
        text = describe(prefs)
        self.assertIn("коротко", text)
        self.assertIn("без технических деталей", text)
        self.assertIn("Telegram", text)
        self.assertIn("тихий режим включён", text)

        hours = describe(
            UserPreferences(quiet_start="23:00", quiet_end="08:00")
        )
        self.assertIn("23:00", hours)
        self.assertIn("08:00", hours)


class PreferencesStoreTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.store = PreferencesStore(self.db)

    def tearDown(self):
        self.db.close()

    def test_defaults_for_unknown_user(self):
        self.assertEqual(self.store.get("missing"), UserPreferences())

    def test_update_and_get_roundtrip(self):
        updated = self.store.update(
            "u1",
            response_style="short",
            avoid_tech=True,
            prefer_telegram=True,
            quiet=True,
            quiet_start="23:00",
            quiet_end="08:00",
        )
        expected = UserPreferences(
            response_style="short",
            avoid_tech=True,
            prefer_telegram=True,
            quiet=True,
            quiet_start="23:00",
            quiet_end="08:00",
        )
        self.assertEqual(updated, expected)
        self.assertEqual(self.store.get("u1"), expected)

        row = self.db.query_one(
            "SELECT avoid_tech, prefer_telegram, quiet, updated_at "
            "FROM preferences WHERE user_id = ?",
            ("u1",),
        )
        self.assertEqual(row["avoid_tech"], 1)
        self.assertEqual(row["prefer_telegram"], 1)
        self.assertEqual(row["quiet"], 1)
        self.assertGreater(row["updated_at"], 0)

    def test_partial_update_keeps_other_fields(self):
        self.store.update("u1", response_style="detailed", avoid_tech=True)
        prefs = self.store.update("u1", prefer_telegram=True)
        self.assertEqual(prefs.response_style, "detailed")
        self.assertTrue(prefs.avoid_tech)
        self.assertTrue(prefs.prefer_telegram)
        self.assertFalse(prefs.quiet)

    def test_invalid_style_is_ignored(self):
        self.store.update("u1", response_style="short")
        prefs = self.store.update("u1", response_style="bogus", quiet=True)
        self.assertEqual(prefs.response_style, "short")
        self.assertTrue(prefs.quiet)

    def test_whitelist_ignores_unknown_fields(self):
        prefs = self.store.update(
            "u1",
            response_style="detailed",
            updated_at=1.0,
            unexpected=True,
        )
        self.assertEqual(prefs, UserPreferences(response_style="detailed"))
        rows = self.db.query("SELECT user_id FROM preferences")
        self.assertEqual([row["user_id"] for row in rows], ["u1"])

    def test_clear(self):
        self.store.update("u1", quiet=True)
        self.store.clear("u1")
        self.assertEqual(self.store.get("u1"), UserPreferences())
        self.assertEqual(
            self.db.query("SELECT * FROM preferences WHERE user_id = ?", ("u1",)),
            [],
        )

    def test_users_are_isolated(self):
        self.store.update("u1", response_style="short")
        self.store.update("u2", response_style="detailed")
        self.assertEqual(self.store.get("u1").response_style, "short")
        self.assertEqual(self.store.get("u2").response_style, "detailed")


class PreferenceServiceTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings()
        self.db = SqliteDatabase(":memory:")
        self.store = PreferencesStore(self.db)
        self.service = PreferenceService(self.settings, self.store)

    def tearDown(self):
        self.db.close()

    def test_enabled_property(self):
        self.assertTrue(self.service.enabled)
        disabled = PreferenceService(
            self.settings.with_overrides(preferences_enabled=False),
            self.store,
        )
        self.assertFalse(disabled.enabled)

    def test_handle_short_style_persists_and_replies(self):
        reply = self.service.handle("Отвечай коротко!", "отвечай коротко", "u1")
        self.assertIsInstance(reply, SpokenReply)
        self.assertEqual(reply.text, "Хорошо, буду отвечать коротко.")
        self.assertFalse(reply.end_session)
        self.assertEqual(self.store.get("u1").response_style, "short")

    def test_handle_other_commands(self):
        cases = [
            ("Подробно", "подробно", "Хорошо, буду отвечать подробно."),
            ("Обычный стиль", "обычный стиль", "Хорошо, буду отвечать обычно."),
            ("Простыми словами", "простыми словами", "Хорошо, буду говорить простыми словами."),
            ("С деталями", "с деталями", "Хорошо, буду использовать технические детали."),
            ("Пиши в телеграм", "пиши в телеграм", "Понял, буду писать в Telegram."),
            ("Отвечай голосом", "отвечай голосом", "Хорошо, отвечаю голосом."),
            ("Помолчи", "помолчи", "Включил тихий режим."),
            ("Включи звук", "включи звук", "Включил звук."),
        ]
        for raw, norm, expected in cases:
            reply = self.service.handle(raw, norm, "u1")
            self.assertEqual(reply.text, expected, raw)

    def test_handle_quiet_hours_and_disable(self):
        reply = self.service.handle(
            "Тихие часы с 23:30 до 7:00",
            "тихие часы с 23 30 до 7 00",
            "u1",
        )
        self.assertEqual(reply.text, "Тихие часы: с 23:30 до 7:00.")
        prefs = self.store.get("u1")
        self.assertEqual((prefs.quiet_start, prefs.quiet_end), ("23:30", "07:00"))

        reply = self.service.handle(
            "Выключи тихие часы", "выключи тихие часы", "u1"
        )
        self.assertEqual(reply.text, "Выключил тихие часы.")
        prefs = self.store.get("u1")
        self.assertEqual((prefs.quiet_start, prefs.quiet_end), ("", ""))

    def test_handle_non_command_and_missing_user(self):
        self.assertIsNone(self.service.handle("привет", "привет", "u1"))
        self.assertIsNone(self.service.handle("подробнее", "подробнее", "u1"))
        self.assertEqual(self.store.get("u1"), UserPreferences())

        reply = self.service.handle("коротко", "коротко", "")
        self.assertEqual(reply.text, "Хорошо, буду отвечать коротко.")

    def test_disabled_service_is_noop(self):
        disabled_store = PreferencesStore(self.db)
        disabled = PreferenceService(
            self.settings.with_overrides(preferences_enabled=False),
            disabled_store,
        )
        self.assertIsNone(disabled.handle("коротко", "коротко", "u1"))
        self.assertEqual(disabled.update("u1", response_style="short"), UserPreferences())
        self.assertEqual(disabled.get("u1"), UserPreferences())
        self.assertEqual(disabled_store.get("u1"), UserPreferences())
        self.assertEqual(disabled.style_instruction("u1"), "")
        self.assertFalse(disabled.prefer_telegram("u1"))
        self.assertFalse(disabled.is_quiet("u1"))

    def test_update_and_get(self):
        prefs = self.service.update("u1", response_style="detailed", quiet=True)
        self.assertEqual(prefs.response_style, "detailed")
        self.assertTrue(prefs.quiet)
        self.assertEqual(self.service.get("u1"), prefs)
        self.assertEqual(self.service.get(""), UserPreferences())

    def test_style_instruction_and_prefer_telegram(self):
        self.assertEqual(self.service.style_instruction("u1"), "")
        self.assertFalse(self.service.prefer_telegram("u1"))
        self.service.update(
            "u1",
            response_style="short",
            avoid_tech=True,
            prefer_telegram=True,
        )
        instruction = self.service.style_instruction("u1")
        self.assertIn("коротко", instruction)
        self.assertIn("простыми словами", instruction)
        self.assertTrue(self.service.prefer_telegram("u1"))

    def test_is_quiet_with_timezone(self):
        self.service.update("u1", quiet_start="23:00", quiet_end="08:00")
        self.assertTrue(
            self.service.is_quiet("u1", now=datetime(2026, 1, 1, 23, 30))
        )
        self.assertFalse(
            self.service.is_quiet("u1", now=datetime(2026, 1, 1, 8, 0))
        )

        msk_service = PreferenceService(
            self.settings.with_overrides(user_timezone="Europe/Moscow"),
            self.store,
        )
        # 20:30 UTC == 23:30 Moscow.
        self.assertTrue(
            msk_service.is_quiet(
                "u1",
                now=datetime(2026, 1, 1, 20, 30, tzinfo=timezone.utc),
            )
        )
        self.assertFalse(
            msk_service.is_quiet(
                "u1",
                now=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
            )
        )

        self.service.update("u1", quiet=True)
        self.assertTrue(
            self.service.is_quiet("u1", now=datetime(2026, 1, 1, 12, 0))
        )

    def test_is_quiet_default_now(self):
        self.service.update("u1", quiet=True)
        self.assertTrue(self.service.is_quiet("u1"))
        self.assertFalse(self.service.is_quiet("u2"))

    def test_describe_and_format_preferences(self):
        self.service.update(
            "u1", response_style="short", prefer_telegram=True, quiet=True
        )
        text = self.service.describe("u1")
        self.assertIn("коротко", text)
        self.assertIn("Telegram", text)
        self.assertIn("тихий режим", text)
        self.assertEqual(self.service.format_preferences("u1"), text)
        self.assertIn("обычно", self.service.describe("nobody"))


if __name__ == "__main__":
    unittest.main()
