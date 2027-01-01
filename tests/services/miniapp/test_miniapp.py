"""The Mini App answers only Telegram-signed calls from the bot's owner."""

import hashlib
import hmac
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

from matrix_alice.bootstrap import build_application
from matrix_alice.services.miniapp import MiniApp, app_url, auth
from matrix_alice.services.miniapp.screens import Screens
from tests.test_bootstrap_telegram import make_settings

TOKEN = "1:abc"
NOW = 1_800_000_000


class FakeRouter:
    def __init__(self, policy_ids=()):
        self.policy = SimpleNamespace(owner_ids=set(policy_ids))
        self.weather = None

    def _prepare(self, ctx):
        return {}

    def _lang(self, ctx):
        return "ru"

    def _city(self, ctx):
        return ""


def make_miniapp(owner="", chat="", alert="", policy_ids=()):
    settings = SimpleNamespace(
        telegram_miniapp_url="https://example.org/app",
        telegram_owner_user_ids=owner,
        telegram_chat_id=chat,
        telegram_alert_chat_id=alert,
        telegram_chat_id_path="/not-read/must-not-be-read",
    )
    return MiniApp(
        FakeRouter(policy_ids), settings, TOKEN, clock=lambda: NOW
    )


def call_handle(app, user_id, **request):
    payload = json.dumps({"init": signed(user_id), **request}).encode()
    return app.handle(payload)


def signed(user_id=100, token=TOKEN, at=NOW, **extra):
    fields = {"auth_date": str(at), "user": json.dumps({"id": user_id, "first_name": "M"}), **extra}
    check = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


class AuthTests(unittest.TestCase):
    def reason(self, data, **kwargs):
        with self.assertRaises(auth.AuthError) as caught:
            auth.validate(data, TOKEN, now=NOW, **kwargs)
        return caught.exception.reason

    def test_signed_data_names_the_user(self):
        self.assertEqual(auth.validate(signed(), TOKEN, now=NOW)["id"], 100)

    def test_forged_changed_and_old_data_is_refused(self):
        self.assertEqual(self.reason(signed(token="2:other")), "signature")
        self.assertEqual(self.reason(signed().replace("100", "101")), "signature")
        self.assertEqual(self.reason(signed() + "&hash=%D0%B0"), "repeated_field")
        self.assertEqual(self.reason(signed(at=NOW - auth.MAX_AGE_SEC - 1)), "expired")
        self.assertEqual(self.reason(""), "missing")

    def test_only_a_plain_https_address_switches_it_on(self):
        url = lambda value: app_url(type("S", (), {"telegram_miniapp_url": value}))
        self.assertEqual(url("https://example.org"), "https://example.org/app")
        self.assertEqual(url("http://example.org"), "")
        self.assertEqual(url("https://example.org/app?x=1"), "")

    def test_app_url_accepts_only_root_or_app_and_fails_closed(self):
        url = lambda value: app_url(type("S", (), {"telegram_miniapp_url": value}))
        self.assertEqual(url("https://example.org/"), "https://example.org/app")
        self.assertEqual(url("https://example.org/app/"), "https://example.org/app")
        bad = (
            "https://example.org/private",
            "https://example.org/app/extra",
            "https://example.org//",
            "http://example.org/app",
            "https://user@example.org/app",
            "https://example.org:bad/app",
            "https://example.org:/app",
            "https://[::1",
            "https://exa mple.org/app",
            "https://example.org/app?x=1",
            "https://example.org/app#x",
            "https://example.org\\\\private",
            "not a url",
        )
        with patch("matrix_alice.services.miniapp.service.log") as logged:
            for value in bad:
                self.assertEqual(url(value), "", value)
            messages = " ".join(str(call) for call in logged.call_args_list)
            self.assertIn("TELEGRAM_MINIAPP_URL", messages)
            for value in bad:
                if value.strip():
                    self.assertNotIn(value.strip(), messages)


class WiringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def build(self, **overrides):
        app = build_application(make_settings(self.tmp.name, **overrides))
        self.addCleanup(lambda: app.db.close() if app.db is not None else None)
        return app

    def test_composition_root_wires_miniapp_and_owner_menu_button(self):
        app = self.build(
            telegram_bot_token=TOKEN,
            telegram_miniapp_url="https://example.org/app",
        )
        self.assertIsNotNone(app.miniapp)
        self.assertIs(app.telegram_router.miniapp, app.miniapp)
        self.assertEqual(app.miniapp.url, "https://example.org/app")

        calls = []

        class Client:
            def set_my_commands(self, items, language_code=None):
                return True

            def set_chat_menu_button(self, **kwargs):
                calls.append(kwargs)
                return True

        class Channel:
            client = Client()

        app.telegram_channel = Channel()
        app._sync_telegram_menu()
        self.assertEqual(
            calls,
            [{
                "chat_id": 100,
                "menu_button": {
                    "type": "web_app",
                    "text": "Matrix",
                    "web_app": {"url": "https://example.org/app"},
                },
            }],
        )

    def test_menu_button_uses_default_when_app_url_is_not_configured(self):
        app = self.build(telegram_bot_token=TOKEN)
        self.assertIsNotNone(app.miniapp)
        self.assertEqual(app.miniapp.url, "")

        calls = []

        class Client:
            def set_chat_menu_button(self, **kwargs):
                calls.append(kwargs)
                return True

        app.telegram_channel = type("Channel", (), {"client": Client()})()
        app._sync_app_button(app.telegram_channel.client)
        self.assertEqual(
            calls, [{"chat_id": 100, "menu_button": {"type": "default"}}]
        )

    def test_no_bot_token_means_no_miniapp(self):
        app = self.build()
        self.assertIsNone(app.miniapp)

    def test_menu_button_uses_only_explicit_owner_ids(self):
        app = self.build(
            telegram_bot_token=TOKEN,
            telegram_miniapp_url="https://example.org/app",
            telegram_owner_user_ids="100, tg:200",
            telegram_chat_id="300",
            telegram_alert_chat_id="400",
        )
        calls = []

        class Client:
            def set_chat_menu_button(self, **kwargs):
                calls.append(kwargs)
                return True

        app._sync_app_button(Client())
        self.assertEqual(
            sorted(call["chat_id"] for call in calls), [100, 200]
        )
        self.assertTrue(all(
            call["menu_button"]["web_app"]["url"] == "https://example.org/app"
            for call in calls
        ))


class OwnerTests(unittest.TestCase):
    def test_explicit_owners_are_exclusive_and_tg_prefix_works(self):
        app = make_miniapp(
            "100, tg:200",
            chat="300",
            alert="400",
            policy_ids=("300", "400", "999"),
        )
        self.assertEqual(app.owners(), {"100", "200"})
        for allowed in (100, 200):
            status, body = call_handle(app, allowed, screen="weather")
            self.assertEqual((status, body["screen"]), (200, "weather"))
        for denied in (300, 400, 999):
            self.assertEqual(
                call_handle(app, denied, screen="weather"),
                (403, {"error": "owner"}),
                denied,
            )

    def test_explicit_malformed_ids_do_not_trigger_fallback(self):
        for raw in ("abc", "-100", "0", "tg:", "tg:abc", "tg:-200", ",,,"):
            app = make_miniapp(raw, chat="300", alert="400")
            self.assertEqual(app.owners(), set(), raw)
            self.assertEqual(
                call_handle(app, 300, screen="weather")[0], 403, raw
            )
        app = make_miniapp("abc, tg:100, -50", chat="300", alert="400")
        self.assertEqual(app.owners(), {"100"})

    def test_missing_explicit_and_missing_default_fails_closed(self):
        app = make_miniapp("", chat="", alert="400")
        self.assertEqual(app.owners(), set())
        self.assertEqual(
            call_handle(app, 400, screen="weather"),
            (403, {"error": "owner"}),
        )

    def test_legacy_positive_default_chat_is_accepted(self):
        app = make_miniapp("", chat="300", alert="400")
        self.assertEqual(app.owners(), {"300"})
        self.assertEqual(
            call_handle(app, 300, screen="weather")[0], 200
        )
        self.assertEqual(
            call_handle(app, 400, screen="weather")[0], 403
        )

    def test_negative_zero_or_malformed_default_chat_fails_closed(self):
        for default in ("-100", "0", "-1", "abc", ""):
            app = make_miniapp("", chat=default, alert="400")
            self.assertEqual(app.owners(), set(), default)
            self.assertEqual(
                call_handle(app, 400, screen="weather")[0], 403, default
            )


class ErrorLoggingTests(unittest.TestCase):
    MARKER = "private-user-marker-not-for-logs"

    def test_handle_failure_logs_type_without_raw_exception(self):
        app = make_miniapp("100")

        def fail(*args):
            raise RuntimeError(self.MARKER)

        app.screens.build = fail
        with patch("matrix_alice.services.miniapp.service.log") as logged:
            status, body = call_handle(app, 100, screen="weather")
        self.assertEqual((status, body), (500, {"error": "failed"}))
        logged.assert_called_once_with(
            "miniapp failed", "weather", "RuntimeError"
        )
        self.assertNotIn(self.MARKER, repr(logged.call_args_list))

    def test_button_failure_logs_type_without_raw_exception(self):
        app = make_miniapp("100")
        app.screens.build = lambda *args: {}

        def fail(*args):
            raise RuntimeError(self.MARKER)

        app._do_task = fail
        with patch("matrix_alice.services.miniapp.operations.log") as logged:
            status, body = call_handle(
                app, 100, screen="weather", verb="task.add", args={"text": "x"}
            )
        self.assertEqual(status, 200)
        self.assertEqual((body["ok"], body["say"], body["text"]), (False, "failed", ""))
        logged.assert_called_once_with(
            "miniapp button failed", "task", "RuntimeError"
        )
        self.assertNotIn(self.MARKER, repr(logged.call_args_list))

    def test_goals_failure_logs_type_without_raw_exception(self):
        def fail(*args):
            raise RuntimeError(self.MARKER)

        router = SimpleNamespace(
            console=SimpleNamespace(goals=SimpleNamespace(list=fail)),
            manages=lambda ctx: True,
        )
        screens = Screens(router)
        with patch("matrix_alice.services.miniapp.screens.log") as logged:
            self.assertIsNone(
                screens._goals(SimpleNamespace(user_key="100"), "ru")
            )
        logged.assert_called_once_with("miniapp goals failed", "RuntimeError")
        self.assertNotIn(self.MARKER, repr(logged.call_args_list))


class EndpointTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = build_application(
            make_settings(tmp.name, telegram_bot_token=TOKEN, telegram_miniapp_url="https://example.org/app")
        )
        self.app = app.miniapp
        self.app.clock = lambda: NOW
        self.app.router.weather = None

    def call(self, init, **request):
        return self.app.handle(json.dumps({"init": init, **request}).encode())

    def test_strangers_get_nothing(self):
        self.assertEqual(self.call(signed(555))[0], 403)
        self.assertEqual(self.call("user=1&hash=2")[0], 401)

    def test_the_owner_adds_and_finishes_a_task(self):
        status, body = self.call(signed(), screen="plan", verb="task.add", args={"text": "milk"})
        self.assertEqual((status, body["ok"]), (200, True))
        number = body["data"]["tasks"][0]["id"]
        body = self.call(signed(), screen="plan", verb="task.done", args={"id": number})[1]
        self.assertEqual([task["text"] for task in body["data"]["done"]], ["milk"])

    def test_every_page_builds(self):
        for screen in (
            "today", "work", "agents", "system", "settings",
            "plan", "weather", "speaker", "more", "server", "memory",
        ):
            status, body = self.call(signed(), screen=screen)
            self.assertEqual((status, body["screen"]), (200, screen))


if __name__ == "__main__":
    unittest.main()
