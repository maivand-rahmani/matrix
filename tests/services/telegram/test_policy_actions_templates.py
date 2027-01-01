import os
import tempfile
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from matrix_alice.config import Settings
from matrix_alice.core.telegram.commands import find_spec
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.integrations.storage.telegram_store import TelegramStore
from matrix_alice.services.telegram.actions import TelegramActionService
from matrix_alice.services.telegram.policy import RateLimiter, TelegramPolicy
from matrix_alice.services.telegram.templates import TemplateService

TZ = "Europe/Moscow"


class FakeClock:
    def __init__(self, value=1_000_000.0):
        self.value = value

    def __call__(self):
        return self.value


class RateLimiterTests(unittest.TestCase):
    def test_per_minute_burst_and_min_interval(self):
        clock = FakeClock(100.0)
        limiter = RateLimiter(now_fn=clock)
        self.assertTrue(limiter.allow("k", per_minute=10, burst=2)[0])
        clock.value = 100.1
        self.assertTrue(limiter.allow("k", per_minute=10, burst=2)[0])
        clock.value = 100.2
        ok, retry = limiter.allow("k", per_minute=10, burst=2)
        self.assertFalse(ok)
        self.assertGreaterEqual(retry, 0.1)
        # Different key is independent
        self.assertTrue(limiter.allow("other", per_minute=10, burst=2)[0])
        # After the burst window (1s for burst=2 -> 30s? max(1,60/2)=30s)
        clock.value = 131.0
        self.assertTrue(limiter.allow("k", per_minute=10, burst=2)[0])
        limiter.reset("k")
        self.assertTrue(limiter.allow("k", per_minute=10, burst=2)[0])

    def test_min_interval_and_per_minute(self):
        clock = FakeClock(0.0)
        limiter = RateLimiter(now_fn=clock)
        self.assertTrue(limiter.allow("a", per_minute=100, burst=100, min_interval=5)[0])
        clock.value = 2.0
        ok, retry = limiter.allow("a", per_minute=100, burst=100, min_interval=5)
        self.assertFalse(ok)
        self.assertAlmostEqual(retry, 3.0)
        clock.value = 5.0
        self.assertTrue(limiter.allow("a", per_minute=100, burst=100, min_interval=5)[0])

        limiter2 = RateLimiter(now_fn=FakeClock(10.0))
        self.assertTrue(limiter2.allow("b", per_minute=2, burst=100)[0])
        self.assertTrue(limiter2.allow("b", per_minute=2, burst=100)[0])
        clock2 = limiter2._now
        clock2.value = 11.0
        ok, retry = limiter2.allow("b", per_minute=2, burst=100)
        self.assertFalse(ok)
        self.assertGreater(retry, 0)


class PolicyTests(unittest.TestCase):
    def make_policy(self, **overrides):
        base = dict(
            telegram_owner_user_ids="10",
            telegram_chat_id="100",
            telegram_allowed_chat_ids="",
            telegram_allowed_user_ids="",
            telegram_access_mode="allowlist",
            user_timezone=TZ,
            telegram_rate_limit_per_min=60,
            telegram_rate_limit_burst=20,
        )
        base.update(overrides)
        return TelegramPolicy(Settings(**base), now_fn=FakeClock(0))

    def test_roles_owner_allowlist_and_open_modes(self):
        policy = self.make_policy()
        self.assertTrue(policy.is_owner("10"))
        self.assertTrue(policy.is_owner("100", "100"))
        self.assertTrue(policy.is_owner("10", "999"))
        self.assertEqual(policy.role_for("10", "555", "private"), "owner")
        self.assertEqual(policy.role_for("20", "555", "private"), "user")
        # group requires allowlist in allowlist mode
        self.assertEqual(policy.role_for("20", "-500", "supergroup"), "blocked")
        self.assertEqual(policy.role_for("20", "555", "private", {"role": "blocked"}), "blocked")
        self.assertEqual(policy.role_for("20", "555", "private", {"role": "admin"}), "admin")

        restricted = self.make_policy(
            telegram_allowed_chat_ids="111",
            telegram_allowed_user_ids="222",
        )
        self.assertEqual(restricted.role_for("222", "111", "private"), "admin")
        self.assertEqual(restricted.role_for("333", "111", "private"), "blocked")
        self.assertEqual(restricted.role_for("222", "999", "private"), "blocked")

        open_policy = self.make_policy(telegram_access_mode="open")
        self.assertEqual(open_policy.role_for("20", "555", "supergroup"), "user")
        self.assertEqual(
            open_policy.role_for("20", "555", "private", {"role": "readonly"}),
            "readonly",
        )

        default_policy = self.make_policy(
            telegram_access_mode="default-chat",
            telegram_chat_id="777",
        )
        self.assertEqual(default_policy.role_for("20", "777", "private"), "owner")
        self.assertEqual(default_policy.role_for("20", "888", "private"), "blocked")

    def test_can_command_respects_roles(self):
        self.assertFalse(TelegramPolicy.can_command("blocked", find_spec("help")))
        self.assertTrue(TelegramPolicy.can_command("readonly", find_spec("help")))
        self.assertTrue(TelegramPolicy.can_command("readonly", find_spec("status")))
        self.assertFalse(TelegramPolicy.can_command("readonly", find_spec("tasks")))
        self.assertFalse(TelegramPolicy.can_command("readonly", find_spec("agent")))
        self.assertTrue(TelegramPolicy.can_command("user", find_spec("tasks")))
        self.assertFalse(TelegramPolicy.can_command("user", find_spec("logs")))
        self.assertTrue(TelegramPolicy.can_command("admin", find_spec("logs")))
        self.assertTrue(TelegramPolicy.can_command("owner", find_spec("audit")))

    def test_check_rate_uses_settings(self):
        policy = self.make_policy(
            telegram_rate_limit_per_min=2, telegram_rate_limit_burst=100
        )
        self.assertTrue(policy.check_rate("1", "2")[0])
        self.assertTrue(policy.check_rate("1", "2")[0])
        self.assertFalse(policy.check_rate("1", "2")[0])

    def test_quiet_hours_and_notification_policy(self):
        store_db = SqliteDatabase(":memory:")
        self.addCleanup(store_db.close)
        store = TelegramStore(store_db)
        policy = self.make_policy(
            telegram_access_mode="open",
            telegram_alert_mute_minutes=15,
        )
        policy.store = store
        # 2026-12-29 23:30 Europe/Moscow = 20:30 UTC
        night = datetime(2026, 12, 29, 20, 30, tzinfo=ZoneInfo("UTC")).timestamp()
        day = datetime(2026, 12, 29, 9, 0, tzinfo=ZoneInfo("UTC")).timestamp()
        record = {"quiet_start": "23:00", "quiet_end": "07:00"}
        self.assertTrue(policy.is_quiet(record, now=night))
        self.assertFalse(policy.is_quiet(record, now=day))
        self.assertFalse(policy.is_quiet({}, now=night))

        # Disabled chat blocks all
        store.upsert_chat("42", now=100)
        store.set_notifications_enabled("42", False, now=100)
        self.assertFalse(
            policy.notifications_allowed("42", critical=True, now=day)
        )
        store.set_notifications_enabled("42", True, now=100)
        # Chat mute blocks
        store.set_muted_until("42", day + 100, now=100)
        self.assertFalse(policy.notifications_allowed("42", now=day))
        store.set_muted_until("42", None, now=100)
        # Quiet hours skip non-critical, allow critical
        store.set_quiet_hours("42", "23:00", "07:00", now=100)
        self.assertFalse(policy.notifications_allowed("42", now=night))
        self.assertTrue(policy.notifications_allowed("42", critical=True, now=night))
        # Global alert mute skips non-critical, allows critical
        store.set_alerts_muted_until(day + 100, now=100)
        self.assertFalse(policy.notifications_allowed("42", now=day))
        self.assertTrue(policy.notifications_allowed("42", critical=True, now=day))

    def test_audit_denial_logs(self):
        policy = self.make_policy()
        policy.audit_denial("x", user_id="1", chat_id="2", action="cmd")


class ActionServiceTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock(1000.0)
        self.db = SqliteDatabase(":memory:")
        self.addCleanup(self.db.close)
        self.store = TelegramStore(self.db, now_fn=self.clock)
        self.svc = TelegramActionService(self.store, now_fn=self.clock)

    def test_persistent_actions_owner_ttl_one_time(self):
        self.assertTrue(self.svc.persistent)
        token = self.svc.create(
            "task_done",
            {"id": 3},
            chat_id="42",
            user_id="7",
            message_id=9,
            ttl_seconds=30,
        )
        self.assertTrue(token.startswith("act:"))
        raw = token[4:]
        self.assertIsNotNone(self.svc.get(raw))
        self.assertIsNone(
            self.svc.claim(raw, user_id="other", chat_id="42")
        )
        self.assertIsNone(
            self.svc.claim(raw, user_id="7", chat_id="other")
        )
        row = self.svc.claim(raw, user_id="7", chat_id="42")
        self.assertEqual(row["action"], "task_done")
        self.assertEqual(row["payload"], {"id": 3})
        self.assertIsNone(self.svc.claim(raw, user_id="7", chat_id="42"))
        self.clock.value += 31
        self.assertIsNone(self.svc.claim(raw, user_id="7", chat_id="42"))
        self.assertEqual(self.svc.callback_data("x").split(":")[0], "act")

    def test_non_one_time_action_reusable_until_ttl(self):
        token = self.svc.create(
            "repeatable",
            {},
            chat_id="42",
            user_id="7",
            ttl_seconds=10,
            one_time=False,
        )
        raw = token[4:]
        self.assertIsNotNone(self.svc.claim(raw, user_id="7", chat_id="42"))
        self.assertIsNotNone(self.svc.claim(raw, user_id="7", chat_id="42"))
        self.clock.value += 11
        self.assertIsNone(self.svc.claim(raw, user_id="7", chat_id="42"))

    def test_memory_fallback_when_store_fails(self):
        class BrokenStore:
            def create_action(self, *a, **k):
                raise RuntimeError("down")

            def get_action(self, *a, **k):
                raise RuntimeError("down")

            def claim_action(self, *a, **k):
                raise RuntimeError("down")

        clock = FakeClock(500.0)
        svc = TelegramActionService(BrokenStore(), now_fn=clock)
        self.assertTrue(svc.persistent)
        token = svc.create(
            "x", {"a": 1}, chat_id="1", user_id="2", ttl_seconds=5
        )
        raw = token[4:]
        self.assertIsNone(svc.claim(raw, user_id="other", chat_id="1"))
        row = svc.claim(raw, user_id="2", chat_id="1")
        self.assertEqual(row["payload"], {"a": 1})
        self.assertIsNone(svc.claim(raw, user_id="2", chat_id="1"))
        late = svc.create("late", {}, user_id="2", chat_id="1", ttl_seconds=5)
        clock.value = 506.0
        self.assertIsNone(svc.claim(late[4:], user_id="2", chat_id="1"))


class TemplateServiceTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.addCleanup(self.db.close)
        self.store = TelegramStore(self.db)
        self.svc = TemplateService(self.store)

    def test_builtins_and_custom_templates(self):
        items = self.svc.list("u1")
        names = [item["name"] for item in items]
        self.assertIn("проверь сервер", names)
        self.assertTrue(all(item["builtin"] for item in items))
        builtin = self.svc.get("u1", "Проверь  Сервер")
        self.assertIsNotNone(builtin)
        self.assertIn("сервер", builtin["text"])
        rendered = self.svc.render("u1", "проверь сервер", "и логи")
        self.assertTrue(rendered)
        self.assertIn("Дополнительно: и логи", rendered)
        self.assertIsNone(self.svc.render("u1", "missing"))

        self.assertTrue(self.svc.add("u1", "Мой  Шаблон", "Сделай {args}"))
        custom = self.svc.get("u1", "мой шаблон")
        self.assertFalse(custom["builtin"])
        self.assertEqual(self.svc.render("u1", "мой шаблон", "отчёт"), "Сделай отчёт")
        self.assertFalse(self.svc.add("u1", "bad", " "))
        self.assertTrue(self.svc.delete("u1", "мой шаблон"))
        self.assertIsNone(self.svc.get("u1", "мой шаблон"))
        self.assertFalse(self.svc.delete("u1", "проверь сервер"))

    def test_no_store_degrades(self):
        svc = TemplateService(None)
        self.assertTrue(svc.list("u1"))
        self.assertFalse(svc.add("u1", "a", "b"))
        self.assertFalse(svc.delete("u1", "a"))


if __name__ == "__main__":
    unittest.main()
