import os
import tempfile
import unittest

from matrix_alice.bootstrap import build_application
from matrix_alice.config import Settings


def make_settings(tmpdir, **overrides):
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
        telegram_owner_user_ids="100",
        telegram_alert_chat_id="100",
        telegram_send_command="",
    )
    values.update(overrides)
    return Settings(**values)


class BootstrapTelegramTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = make_settings(self.tmp.name)
        self.app = build_application(self.settings)
        self.addCleanup(self._close)

    def _close(self):
        db = getattr(self.app, "db", None)
        if db is not None:
            db.close()

    def test_wires_all_telegram_services(self):
        app = self.app
        for name in (
            "telegram_store",
            "telegram_policy",
            "telegram_actions",
            "telegram_alerts",
            "telegram_voice",
            "telegram_templates",
            "telegram_export",
            "telegram_agent_settings",
            "telegram_responder",
            "telegram_router",
            "telegram_bridge",
            "telegram_channel",
        ):
            self.assertIsNotNone(getattr(app, name), name)
        self.assertIsNotNone(app.digest.work_monitor)
        self.assertIsNotNone(app.digest.jobs)
        self.assertIsNotNone(app.digest.alerts)
        self.assertIsNotNone(app.telegram_bridge.on_update)
        self.assertIsNotNone(app.telegram_bridge.responder)
        self.assertIs(app.telegram_bridge.dedupe_store, app.telegram_store)
        self.assertIs(app.telegram_bridge.state_store, app.outbox)
        self.assertIs(app.telegram_router.store, app.telegram_store)
        self.assertIs(app.telegram_router.policy, app.telegram_policy)
        self.assertIs(app.telegram_router.exporter, app.telegram_export)
        self.assertIs(app.telegram_router.voice, app.telegram_voice)
        self.assertIs(app.telegram_router.templates, app.telegram_templates)
        self.assertIs(app.telegram_router.alerts, app.telegram_alerts)
        self.assertIs(app.telegram_router.identity, app.identity)
        self.assertIs(app.telegram_router.audit, app.audit)
        self.assertIs(app.telegram_alerts.store, app.telegram_store)
        self.assertIs(
            app.telegram_alerts.actions,
            app.telegram_actions,
        )
        maintenance = app.maintenance
        self.assertIs(
            getattr(maintenance, "telegram_store", None), app.telegram_store
        )
        self.assertIsNotNone(getattr(app.watchdog, "issue_callback", None))
        # Alert loop evaluation should not raise and should report components.
        self.assertIsInstance(app._evaluate_alerts(), list)

    def test_menu_sync_uses_bot_commands(self):
        commands = []

        class Client:
            def set_my_commands(self, items, language_code=None):
                commands.append((language_code, items))
                return True

        class Channel:
            client = Client()

        self.app.telegram_channel = Channel()
        self.app._sync_telegram_menu()
        self.assertEqual([code for code, _items in commands], [None, "ru"])
        for _code, items in commands:
            names = [item["command"] for item in items]
            self.assertEqual(names[:2], ["menu", "music"])
            self.assertIn("status", names)
            self.assertLessEqual(len(names), 12)
        # Broken channel is tolerated.
        class Broken:
            def set_my_commands(self, items):
                raise RuntimeError("boom")

        class BadChannel:
            client = Broken()

        self.app.telegram_channel = BadChannel()
        self.app._sync_telegram_menu()

    def test_stop_background_is_safe(self):
        self.app.stop_background()
        self.assertTrue(self.app.stop_event.is_set())

    def test_degraded_mode_without_storage(self):
        app = build_application(
            make_settings(self.tmp.name, storage_path=self.tmp.name)
        )
        self.assertIsNone(app.db)
        self.assertEqual(app.stores, {})
        self.assertIsNone(app.telegram_store)
        self.assertIsNone(app.memory)
        self.assertIsNone(app.personal)
        self.assertIsNone(app.digest)
        self.assertIsNotNone(app.telegram_policy)
        self.assertIsNotNone(app.telegram_alerts)
        self.assertIsNotNone(app.telegram_router)
        self.assertIsNotNone(app.telegram_bridge)
        self.assertIsInstance(app._evaluate_alerts(), list)


if __name__ == "__main__":
    unittest.main()
