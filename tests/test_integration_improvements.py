import os
import re
import tempfile
import time
import unittest

from matrix_alice.bootstrap import build_application, telegram_on_message
from matrix_alice.config import Settings
from matrix_alice.core.dialogue.models import IncomingYandexRequest
from matrix_alice.core.safety.agent_policy import evaluate_permission
from matrix_alice.integrations.llm.opencode import OpenCodeClient
from matrix_alice.services.agent.session_context import SessionContextManager
from matrix_alice.services.dialogue.state import UserState


def _make_settings(tmpdir, **overrides):
    values = dict(
        storage_path=os.path.join(tmpdir, "matrix.sqlite3"),
        opencode_password="test-password",
        opencode_go_api_key="",
        telegram_bot_token="",
        telegram_bot_token_path=os.path.join(tmpdir, "missing-token"),
        telegram_chat_id_path=os.path.join(tmpdir, "missing-chat"),
        yandex_x_token="",
        yandex_x_token_path=os.path.join(tmpdir, "missing-yandex"),
        yandex_session_path=os.path.join(tmpdir, "yandex-session.json"),
        jev_enabled=False,
        risk_policy_enabled=True,
        inline_wait_sec=0.0,
        direct_inline_wait_sec=0.0,
        telegram_bridge_enabled=False,
        scheduler_enabled=False,
        watchdog_enabled=False,
    )
    values.update(overrides)
    return Settings(**values)


class BootstrapIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.settings = _make_settings(self.tmpdir.name)
        self.app = build_application(self.settings)
        self.addCleanup(self._close_app)

    def _close_app(self):
        db = getattr(self.app, "db", None)
        if db is not None:
            db.close()

    def _say(self, user_id, text, session_id="s1"):
        return self.app.conversation.handle_yandex(
            IncomingYandexRequest(
                user_id=user_id,
                session_id=session_id,
                message_id=time.time_ns(),
                command=text,
                utterance=text,
            )
        )

    def _telegram(self, user_id, text):
        return telegram_on_message(
            self.app.conversation,
            self.app.registry,
            user_id,
            text,
        )["text"]

    def test_bootstrap_wires_services_and_stores(self):
        app = self.app
        self.assertIsNotNone(app.db)
        for name in ("identity", "audit", "outbox", "memory", "jobs"):
            self.assertIn(name, app.stores)
        self.assertIsNotNone(app.identity)
        self.assertIsNotNone(app.audit)
        self.assertIsNotNone(app.maintenance)
        self.assertIsNotNone(app.outbox)
        self.assertIsNotNone(app.session_context)
        self.assertIs(app.conversation.identity, app.identity)
        self.assertIs(app.conversation.audit, app.audit)
        self.assertIs(app.memory.identity, app.identity)
        self.assertIs(app.preferences.identity, app.identity)
        self.assertIs(app.personal.identity, app.identity)
        self.assertIsNotNone(app.digest.preferences)
        self.assertIsNotNone(app.telegram_bridge.state_store)
        self.assertIsNotNone(app.delivery.outbox)

    def test_cross_channel_link_migrates_memory_preferences_and_profile(self):
        self.assertIn("Запомнил", self._say("ya-main", "запомни я люблю кофе").text)
        self.assertIn(
            "Europe/Berlin",
            self._say("ya-main", "мой часовой пояс Europe/Berlin").text,
        )
        # Telegram starts the link, Yandex redeems it: the existing Yandex
        # profile data must follow the canonical Telegram identity.
        code_text = self._telegram("tg:777", "код привязки")
        self.assertIn("Код привязки", code_text)
        match = re.search(r"\d{6}", code_text)
        self.assertIsNotNone(match)
        code = match.group(0)
        reply = self._say("ya-main", f"привязать {code}")
        self.assertIn("привязан", reply.text)
        self.assertEqual(self.app.identity.resolve("ya-main"), "tg:777")
        self.assertEqual(self.app.identity.resolve("tg:777"), "tg:777")

        self.assertIn(
            "я люблю кофе", self._telegram("tg:777", "что ты помнишь")
        )
        self.assertIn(
            "Europe/Berlin", self._telegram("tg:777", "часовой пояс")
        )
        profile = self._telegram("tg:777", "мой профиль")
        self.assertIn("Профиль привязан", profile)
        self.assertIn("Telegram", profile)
        self.assertEqual(
            self.app.preferences.resolve_timezone_name("ya-main"),
            "Europe/Berlin",
        )

        unlink = self._telegram("tg:777", "отвязать профиль")
        self.assertIn("отвязан", unlink)
        self.assertEqual(self.app.identity.resolve("ya-main"), "ya-main")

    def test_risky_confirmation_creates_audit_events_with_trace(self):
        reply = self._say("u-audit", "удали все файлы в проекте")
        self.assertIn("подтверждаю", reply.text)
        events = self.app.audit.recent(10)
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["action"], "risky_confirmation_required")
        self.assertTrue(event["trace_id"])
        self.assertIn("удали все файлы", event["detail"])

        declined = self._say("u-audit", "нет")
        self.assertTrue(declined.text)
        actions = [item["action"] for item in self.app.audit.recent(10)]
        self.assertIn("confirmation_declined", actions)

    def test_maintenance_runs_with_real_stores(self):
        summary = self.app.maintenance.run_once(now=time.time())
        self.assertEqual(summary["errors"], [])
        self.assertIn("metrics_purged", summary)
        self.assertIn("stale_jobs_recovered", summary)


class PermissionProfileWiringTests(unittest.TestCase):
    def test_session_payload_uses_deny_rules_for_secrets(self):
        client = OpenCodeClient(
            "http://127.0.0.1:1",
            "opencode",
            "pw",
            settings=Settings(agent_permission_profile_enabled=True),
            sleep=lambda _: None,
        )
        payload = client._session_payload("title", "/srv/project", None)
        rules = payload["permissions"]
        self.assertEqual(rules[0]["effect"], "allow")
        self.assertTrue(
            any(
                rule["effect"] == "deny" and rule["resource"] == "*.env"
                for rule in rules
            )
        )
        self.assertEqual(
            evaluate_permission("read", "/root/.secrets/opencode-password", rules),
            "deny",
        )
        self.assertEqual(
            evaluate_permission("edit", "/srv/project/.env", rules), "deny"
        )
        self.assertEqual(
            evaluate_permission("read", "/srv/project/app.py", rules), "allow"
        )

    def test_permission_profile_can_be_disabled(self):
        client = OpenCodeClient(
            "http://127.0.0.1:1",
            "opencode",
            "pw",
            settings=Settings(agent_permission_profile_enabled=False),
            sleep=lambda _: None,
        )
        payload = client._session_payload("title", "/srv/project", None)
        self.assertEqual(
            payload["permissions"],
            [{"action": "*", "resource": "*", "effect": "allow"}],
        )


class FakeContextOpenCode:
    def __init__(self, usage_sequence, compact_result=True):
        self.usage_sequence = list(usage_sequence)
        self.compact_result = compact_result
        self.created = []
        self.deleted = []
        self.compacted = []

    def create_session(self, title, directory, model=None):
        sid = f"sid-{len(self.created) + 1}"
        self.created.append((title, directory, model))
        return sid

    def delete_session(self, sid):
        self.deleted.append(sid)

    def set_model(self, sid, model):
        return True

    def context_usage(self, sid):
        if self.usage_sequence:
            return self.usage_sequence.pop(0)
        return {"estimatedTotal": 10}

    def compact_session(self, sid, delivery="steer"):
        self.compacted.append((sid, delivery))
        return self.compact_result

    def session_inbox(self, sid):
        return []


class UserStateSessionContextTests(unittest.TestCase):
    def test_reused_session_is_compacted_when_over_threshold(self):
        settings = Settings(
            session_ttl=3600,
            agent_context_compact_tokens=100,
            agent_context_compact_max_retries=1,
            agent_context_compact_retry_delay_sec=0.0,
        )
        client = FakeContextOpenCode(
            usage_sequence=[
                {"estimatedTotal": 50},
                {"estimatedTotal": 500},
                {"estimatedTotal": 40},
            ]
        )
        manager = SessionContextManager(client, settings, sleep=lambda _: None)
        state = UserState("u1", client, settings, session_context=manager)
        sid, fresh = state.session()
        self.assertEqual((sid, fresh), ("sid-1", True))
        self.assertEqual(state.session()[0], "sid-1")
        sid2, fresh2 = state.session()
        self.assertEqual((sid2, fresh2), ("sid-1", False))
        self.assertEqual(client.compacted, [("sid-1", "steer")])

    def test_failed_compaction_rotates_and_deletes_old_session(self):
        settings = Settings(
            session_ttl=3600,
            agent_context_compact_tokens=100,
            agent_context_compact_max_retries=1,
            agent_context_compact_retry_delay_sec=0.0,
        )
        client = FakeContextOpenCode(
            usage_sequence=[{"estimatedTotal": 500}],
            compact_result=None,
        )
        manager = SessionContextManager(client, settings, sleep=lambda _: None)
        state = UserState("u1", client, settings, session_context=manager)
        self.assertEqual(state.session()[0], "sid-1")
        sid, fresh = state.session()
        self.assertEqual((sid, fresh), ("sid-2", True))
        deadline = time.time() + 1.0
        while not client.deleted and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(client.deleted, ["sid-1"])


if __name__ == "__main__":
    unittest.main()
