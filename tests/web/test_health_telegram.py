import json
import threading
import unittest
import urllib.request
from unittest.mock import patch

from matrix_alice.web.http import AliceHTTPServer


class FakeClient:
    available = True


class FakeChannel:
    def __init__(self, bot_configured=True, client=None):
        self.bot_configured = bot_configured
        self.client = client or FakeClient()


class FakePolicy:
    access_mode = "allowlist"


class FakeAlerts:
    def __init__(self, status=None, error=None):
        self._status = status or {"active_count": 2, "muted": True}
        self._error = error

    def status(self):
        if self._error:
            raise self._error
        return self._status


class FakeStore:
    def __init__(self, count=3, error=None):
        self.count = count
        self.error = error


class TelegramHealthApp:
    def __init__(self):
        self.telegram_available = True
        self.telegram_channel = FakeChannel()
        self.telegram_policy = FakePolicy()
        self.telegram_alerts = FakeAlerts()
        self.telegram_store = FakeStore()
        self.yandex_available = False
        self.direct_available = False
        self.db = None
        self.stores = {}


class TelegramHealthTests(unittest.TestCase):
    def setUp(self):
        self.app = TelegramHealthApp()
        self.log_patch = patch(
            "matrix_alice.web.http.handler.log", lambda *a, **k: None
        )
        self.log_patch.start()
        self.server = AliceHTTPServer(("127.0.0.1", 0), self.app)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True
        )
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.log_patch.stop()

    def get(self, path="/health"):
        with urllib.request.urlopen(
            f"http://127.0.0.1:{self.port}{path}", timeout=5
        ) as resp:
            return resp.status, json.loads(resp.read())

    def test_telegram_health_extras(self):
        status, payload = self.get()
        self.assertEqual(status, 200)
        self.assertTrue(payload["telegram_configured"])
        tg = payload["components"]["telegram"]
        self.assertEqual(tg["status"], "ok")
        self.assertTrue(tg["configured"])
        self.assertTrue(tg["bot_configured"])
        self.assertEqual(tg["access_mode"], "allowlist")
        self.assertEqual(tg["alerts_active"], 2)
        self.assertTrue(tg["alerts_muted"])

    def test_degraded_without_bot_token_and_tolerant_of_errors(self):
        self.app.telegram_channel = FakeChannel(bot_configured=False)
        self.app.telegram_alerts = FakeAlerts(error=RuntimeError("x"))
        self.app.telegram_store = FakeStore(error=RuntimeError("y"))
        status, payload = self.get()
        self.assertEqual(status, 200)
        tg = payload["components"]["telegram"]
        self.assertEqual(tg["status"], "degraded")
        self.assertFalse(tg["bot_configured"])
        self.assertNotIn("alerts_active", tg)
        self.assertEqual(payload["status"], "degraded")

    def test_disabled_telegram_component(self):
        self.app.telegram_available = False
        status, payload = self.get()
        self.assertEqual(status, 200)
        tg = payload["components"]["telegram"]
        self.assertEqual(tg["status"], "disabled")
        self.assertFalse(tg["configured"])


if __name__ == "__main__":
    unittest.main()
