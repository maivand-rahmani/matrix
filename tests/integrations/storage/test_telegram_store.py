import unittest

from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.integrations.storage.telegram_store import TelegramStore


class TelegramStoreTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.addCleanup(self.db.close)
        self.now = 1_000_000.0
        self.store = TelegramStore(self.db, now_fn=lambda: self.now)

    def test_init_is_idempotent(self):
        again = TelegramStore(self.db, now_fn=lambda: self.now)
        self.assertEqual(again.stats()["chats"], 0)
        self.assertEqual(self.store.stats()["widgets"], 0)

    def test_chats_upsert_and_flags(self):
        chat = self.store.upsert_chat(
            "42",
            chat_type="private",
            title="Alice",
            username="alice",
            user_id="42",
            canonical_id="u:alice",
            role="owner",
            now=100,
        )
        self.assertEqual(chat["chat_id"], "42")
        self.assertTrue(chat["notifications_enabled"])
        self.assertEqual(chat["last_seen_at"], 100)
        self.store.upsert_chat("42", title="Alice 2", now=200)
        chat = self.store.get_chat("42")
        self.assertEqual(chat["title"], "Alice 2")
        self.assertEqual(chat["username"], "alice")
        self.assertEqual(chat["last_seen_at"], 200)
        self.store.set_chat_role("42", "admin", now=300)
        self.assertEqual(self.store.get_chat("42")["role"], "admin")
        self.store.set_notifications_enabled("42", False, now=400)
        self.assertFalse(self.store.get_chat("42")["notifications_enabled"])
        self.store.set_muted_until("42", 555, now=400)
        self.assertEqual(self.store.get_chat("42")["muted_until"], 555)
        self.store.set_muted_until("42", None, now=401)
        self.assertIsNone(self.store.get_chat("42")["muted_until"])
        self.store.set_quiet_hours("42", "23:00", "07:30", now=402)
        chat = self.store.get_chat("42")
        self.assertEqual((chat["quiet_start"], chat["quiet_end"]), ("23:00", "07:30"))

        # _ensure_chat creates missing rows on flag setters
        self.store.set_notifications_enabled("99", False, now=500)
        self.assertIsNotNone(self.store.get_chat("99"))
        self.store.update_chat_identity(
            "99", user_id="u99", canonical_id="u:99", now=501
        )
        self.assertEqual(self.store.get_chat("99")["canonical_id"], "u:99")

    def test_list_chats_and_canonical_migration(self):
        self.store.upsert_chat("1", canonical_id="u:old", now=100)
        self.store.upsert_chat("2", canonical_id="u:other", now=200)
        self.assertEqual(
            [r["chat_id"] for r in self.store.list_chats()], ["2", "1"]
        )
        self.store.migrate_chat_canonical("u:old", "u:new")
        self.assertEqual(self.store.get_chat("1")["canonical_id"], "u:new")
        # no-op cases
        self.store.migrate_chat_canonical("", "u:new")
        self.store.migrate_chat_canonical("u:new", "u:new")

    def test_settings_crud_and_user_migration(self):
        self.store.set_setting(
            "user", "u1", "telegram_text", "agent", "build", updated_by="test", now=10
        )
        self.assertEqual(
            self.store.get_setting("user", "u1", "telegram_text", "agent"), "build"
        )
        self.store.set_setting(
            "user", "u1", "telegram_text", "agent", "plan", now=20
        )
        self.assertEqual(
            self.store.get_setting("user", "u1", "telegram_text", "agent"), "plan"
        )
        self.store.set_setting("chat", "42", "telegram_text", "notify", "0")
        self.assertEqual(
            [r["key"] for r in self.store.list_settings(scope_type="user")],
            ["agent"],
        )
        self.assertEqual(
            len(self.store.list_settings(key="agent", surface="telegram_text")), 1
        )
        self.assertTrue(self.store.delete_setting("user", "u1", "telegram_text", "agent"))
        self.assertFalse(
            self.store.delete_setting("user", "u1", "telegram_text", "agent")
        )
        self.assertIsNone(
            self.store.get_setting("user", "u1", "telegram_text", "agent")
        )

        # Migration copies missing keys, keeps existing target values, removes old.
        self.store.set_setting("user", "old", "telegram_text", "agent", "old-agent")
        self.store.set_setting("user", "old", "telegram_text", "notify", "0")
        self.store.set_setting("user", "new", "telegram_text", "agent", "new-agent")
        moved = self.store.migrate_user_settings("old", "new")
        self.assertEqual(moved, 1)
        self.assertEqual(
            self.store.get_setting("user", "new", "telegram_text", "agent"),
            "new-agent",
        )
        self.assertEqual(
            self.store.get_setting("user", "new", "telegram_text", "notify"), "0"
        )
        self.assertEqual(self.store.list_settings(scope_id="old"), [])
        self.assertEqual(self.store.migrate_user_settings("old", "new"), 0)

    def test_actions_claim_owner_ttl_and_purge(self):
        self.store.create_action(
            "tok1",
            "accept",
            {"id": 7},
            chat_id="42",
            user_id="42",
            message_id=10,
            ttl_seconds=60,
            now=100,
        )
        action = self.store.get_action("tok1")
        self.assertEqual(action["payload"], {"id": 7})
        self.assertTrue(action["one_time"])
        # wrong owner/chat does not consume
        self.assertIsNone(self.store.claim_action("tok1", user_id="other", now=110))
        self.assertIsNone(self.store.claim_action("tok1", chat_id="other", now=110))
        claimed = self.store.claim_action(
            "tok1", user_id="42", chat_id="42", now=120
        )
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["used_at"], 120)
        # second claim denied
        self.assertIsNone(self.store.claim_action("tok1", user_id="42", now=121))

        self.store.create_action(
            "tok2", "old", ttl_seconds=10, one_time=False, now=100
        )
        self.assertIsNone(self.store.claim_action("tok2", now=111))
        self.store.create_action(
            "tok3", "multi", ttl_seconds=100, one_time=False, now=100
        )
        self.assertIsNotNone(self.store.claim_action("tok3", now=110))
        self.assertIsNotNone(self.store.claim_action("tok3", now=120))
        self.assertEqual(self.store.purge_expired_actions(now=250), 3)

    def test_command_log_recent_filters_and_purge(self):
        for i in range(4):
            self.store.log_command(
                chat_id="42",
                user_id="42" if i % 2 == 0 else "99",
                command="/ping" if i < 2 else "/status",
                args_redacted="x" * 600,
                result="ok" if i != 3 else "error",
                duration_ms=5,
                ts=100 + i,
            )
        rows = self.store.recent_commands(10)
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["command"], "/status")
        self.assertLessEqual(len(rows[0]["args_redacted"]), 500)
        self.assertEqual(len(self.store.recent_commands(10, user_id="42")), 2)
        self.assertEqual(
            len(self.store.recent_commands(10, result="error")), 1
        )
        self.assertEqual(self.store.purge_commands(102), 2)
        self.assertEqual(len(self.store.recent_commands(10)), 2)

    def test_widgets_lifecycle_and_expiry(self):
        self.store.save_widget(
            "42", 5, "sessions", '{"r":1}', caption="cap", ttl_seconds=60, now=100
        )
        row = self.store.get_widget("42", 5)
        self.assertEqual(row["widget_type"], "sessions")
        self.assertEqual(row["state_json"], '{"r":1}')
        self.assertIsNone(self.store.get_widget("42", "bad"))
        self.assertTrue(self.store.update_widget_state("42", 5, '{"r":2}', now=110))
        self.assertEqual(self.store.get_widget("42", 5)["state_json"], '{"r":2}')
        self.assertFalse(self.store.update_widget_state("42", 999, "{}"))
        self.store.save_widget("42", 6, "status", "{}", ttl_seconds=500, now=100)
        self.assertEqual(self.store.count_widgets(now=120), 2)
        self.assertEqual(len(self.store.list_widgets(now=120)), 2)
        self.assertEqual(
            len(self.store.list_widgets(now=120, widget_type="status")), 1
        )
        # expires at 160
        self.assertEqual(self.store.count_widgets(now=160), 1)
        self.assertEqual(self.store.purge_expired_widgets(now=160), 1)
        self.assertTrue(self.store.delete_widget("42", 6))
        self.assertFalse(self.store.delete_widget("42", 6))
        self.assertFalse(self.store.delete_widget("42", "bad"))

    def test_templates_and_migration(self):
        self.assertFalse(self.store.upsert_template("u1", "", "text"))
        self.assertFalse(self.store.upsert_template("u1", "name", "  "))
        self.assertTrue(self.store.upsert_template("u1", "Проверь  Ёлку", "one"))
        self.assertTrue(self.store.upsert_template("u1", "проверь елку", "two"))
        rows = self.store.list_templates("u1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["text"], "two")
        self.assertEqual(self.store.get_template("u1", "ПРОВЕРЬ ЕЛКУ")["text"], "two")
        self.assertIsNone(self.store.get_template("u1", ""))
        self.assertTrue(self.store.delete_template("u1", "проверь елку"))

        self.store.upsert_template("old", "a", "old-a")
        self.store.upsert_template("old", "b", "old-b")
        self.store.upsert_template("new", "a", "new-a")
        moved = self.store.migrate_user_templates("old", "new")
        self.assertEqual(moved, 1)
        self.assertEqual(self.store.get_template("new", "a")["text"], "new-a")
        self.assertEqual(self.store.get_template("new", "b")["text"], "old-b")
        self.assertEqual(self.store.list_templates("old"), [])

    def test_export_jobs(self):
        job_id = self.store.create_export_job(
            "u1", "42", "all", "md", now=100
        )
        self.assertGreater(job_id, 0)
        self.store.finish_export_job(
            job_id, status="done", file_path="/tmp/x.md", now=200
        )
        row = self.db.query_one(
            "SELECT * FROM telegram_export_jobs WHERE id = ?", (job_id,)
        )
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["file_path"], "/tmp/x.md")
        self.assertEqual(row["finished_at"], 200)

    def test_processed_updates_dedupe_and_purge(self):
        self.assertTrue(self.store.mark_update_seen(10, now=100))
        self.assertFalse(self.store.mark_update_seen(10, now=101))
        self.assertTrue(self.store.is_update_seen(10))
        self.assertFalse(self.store.is_update_seen("bad"))
        self.assertTrue(self.store.mark_update_seen("bad", now=100))
        self.assertEqual(self.store.purge_seen_updates(101), 1)
        self.assertFalse(self.store.is_update_seen(10))
        # old rows are pruned on insert once beyond ttl
        self.assertTrue(self.store.mark_update_seen(20, now=1000, ttl_seconds=60))
        self.assertTrue(self.store.mark_update_seen(21, now=2000, ttl_seconds=60))
        self.assertFalse(self.store.is_update_seen(20))

    def test_alert_state_and_mute(self):
        self.assertIsNone(self.store.get_alert("x"))
        self.store.set_alert(
            "health:disk",
            severity="warn",
            active=True,
            message="disk full",
            last_sent_at=100,
            now=100,
        )
        alert = self.store.get_alert("health:disk")
        self.assertTrue(alert["active"])
        self.assertEqual(alert["message"], "disk full")
        # preserves last_sent_at when omitted
        self.store.set_alert(
            "health:disk", severity="warn", active=False, message="ok", now=200
        )
        alert = self.store.get_alert("health:disk")
        self.assertFalse(alert["active"])
        self.assertEqual(alert["last_sent_at"], 100)
        states = self.store.list_alert_states()
        self.assertEqual(len(states), 1)
        self.store.set_alerts_muted_until(500, now=100)
        self.assertEqual(self.store.get_alerts_muted_until(), 500)
        self.assertGreaterEqual(len(self.store.list_alert_states()), 2)
        self.store.set_alerts_muted_until(0, now=110)
        self.assertEqual(self.store.get_alerts_muted_until(), 0)

    def test_stats_and_purge_helpers(self):
        self.store.upsert_chat("1", now=100)
        self.store.set_setting("chat", "1", "", "notify", "0")
        self.store.create_action("t", "x", ttl_seconds=1, now=100)
        self.store.log_command(command="/ping", ts=100)
        self.store.save_widget("1", 1, "status", "{}", ttl_seconds=1000, now=100)
        self.store.upsert_template("u", "n", "t")
        stats = self.store.stats(now=100)
        self.assertEqual(stats["chats"], 1)
        self.assertEqual(stats["settings"], 1)
        self.assertEqual(stats["actions"], 1)
        self.assertEqual(stats["commands"], 1)
        self.assertEqual(stats["widgets"], 1)
        self.assertEqual(stats["templates"], 1)
        result = self.store.purge_expired(now=2000)
        self.assertEqual(result["actions"], 1)
        self.assertEqual(result["widgets"], 1)
        self.assertEqual(self.store.purge_before(101), 1)
        self.assertEqual(self.store.purge_old(101), 0)


if __name__ == "__main__":
    unittest.main()
