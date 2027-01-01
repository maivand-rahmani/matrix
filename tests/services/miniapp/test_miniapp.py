"""The Mini App answers only Telegram-signed calls from the bot's owner."""

import hashlib
import hmac
import json
import tempfile
import unittest
from urllib.parse import urlencode

from matrix_alice.bootstrap import build_application
from matrix_alice.services.miniapp import app_url, auth
from tests.test_bootstrap_telegram import make_settings

TOKEN = "1:abc"
NOW = 1_800_000_000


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
        for screen in ("today", "plan", "weather", "speaker", "more", "server", "memory", "settings"):
            status, body = self.call(signed(), screen=screen)
            self.assertEqual((status, body["screen"]), (200, screen))


if __name__ == "__main__":
    unittest.main()
