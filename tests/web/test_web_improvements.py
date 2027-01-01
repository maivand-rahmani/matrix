import json
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from matrix_alice.core.dialogue.models import SpokenReply
from matrix_alice.services.security import RequestGuard
from matrix_alice.web.http import AliceHTTPServer
from matrix_alice.config import Settings


class StubConversation:
    def handle_yandex(self, request):
        return SpokenReply("ok", end_session=False)

    def handle_test(self, data):
        return 200, {"status": "started"}

    def handle_jev(self, data):
        return 200, {"decision": {}}


class FakeProvider:
    def provider_state(self):
        return {"status": "ok", "state": "closed"}


class FakeAudit:
    def recent(self, limit=50):
        return [{"action": "risky_confirmation_required", "limit": limit}]


class StubApp:
    def __init__(self):
        self.conversation = StubConversation()
        self.yandex_available = True
        self.direct_available = True
        self.opencode = FakeProvider()
        self.audit = FakeAudit()


class WebImprovementTests(unittest.TestCase):
    def setUp(self):
        self.app = StubApp()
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

    def request(self, path="/", headers=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            headers=dict(headers or {}),
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            body = exc.read()
            exc.close()
            return exc.code, json.loads(body)

    def test_health_components_and_providers(self):
        status, payload = self.request("/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")
        self.assertTrue(payload["ready"])
        self.assertEqual(payload["providers"]["opencode"]["state"], "closed")
        self.assertIn("components", payload)

    def test_degraded_storage_reported_but_ready(self):
        self.app.db = None
        self.app.stores = {}
        self.app.maintenance = None
        status, payload = self.request("/")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "degraded")
        self.assertTrue(payload["ready"])
        self.assertEqual(payload["components"]["storage"]["status"], "degraded")

    def test_audit_endpoint_local_only(self):
        status, payload = self.request("/audit?limit=5")
        self.assertEqual(status, 200)
        self.assertEqual(payload["events"][0]["limit"], 5)
        self.app.guard = RequestGuard(Settings())
        status, payload = self.request(
            "/audit", headers={"X-Forwarded-For": "1.2.3.4"}
        )
        self.assertEqual(status, 403)

    def test_readyz(self):
        status, payload = self.request("/readyz")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ready"])


if __name__ == "__main__":
    unittest.main()
