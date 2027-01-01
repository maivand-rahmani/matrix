import json
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from matrix_alice.config import Settings
from matrix_alice.core.dialogue.models import IncomingYandexRequest, SpokenReply
from matrix_alice.services.security import RequestGuard
from matrix_alice.web.http import AliceHTTPServer


class StubConversation:
    def __init__(self):
        self.requests = []
        self.test_requests = []
        self.jev_requests = []

    def handle_yandex(self, request):
        self.requests.append(request)
        return SpokenReply("привет от навыка", end_session=False)

    def handle_test(self, data):
        self.test_requests.append(data)
        if not (data.get("command") or "").strip():
            return 400, {"error": "empty command"}
        return 200, {"status": "started"}

    def handle_jev(self, data):
        self.jev_requests.append(data)
        return 200, {"decision": {"intent": "task"}}


class StubApplication:
    def __init__(self):
        self.conversation = StubConversation()
        self.yandex_available = True
        self.direct_available = True


class WebTests(unittest.TestCase):
    def setUp(self):
        self.app = StubApplication()
        self.log_patch = patch("matrix_alice.web.http.handler.log", lambda *a, **k: None)
        self.log_patch.start()
        self.server = AliceHTTPServer(("127.0.0.1", 0), self.app)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.log_patch.stop()

    def url(self, path="/"):
        return f"http://127.0.0.1:{self.port}{path}"

    def request(self, method="GET", path="/", payload=None):
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            self.url(path), data=data, method=method, headers=headers
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                body = resp.read()
                return resp.status, resp.headers, body
        except urllib.error.HTTPError as exc:
            body = exc.read()
            exc.close()
            return exc.code, exc.headers, body

    def test_health_get_and_cors(self):
        status, headers, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Access-Control-Allow-Origin"], "*")
        payload = json.loads(body)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["service"], "matrix-alice")
        self.assertTrue(payload["yandex_configured"])
        self.assertTrue(payload["direct_configured"])
        self.assertIn("ts", payload)

    def test_head_and_options(self):
        status, _, body = self.request("HEAD", "/")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        status, _, body = self.request("OPTIONS", "/")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"status": "ok"})

    def test_yandex_post_parsing_and_reply(self):
        payload = {
            "session": {
                "session_id": "sid",
                "message_id": 7,
                "user": {"user_id": "user-1"},
            },
            "request": {"command": "  помощь  ", "original_utterance": "помощь"},
        }
        status, _, body = self.request("POST", "/", payload)
        self.assertEqual(status, 200)
        self.assertEqual(
            json.loads(body),
            {
                "response": {"text": "привет от навыка", "end_session": False},
                "version": "1.0",
            },
        )
        self.assertEqual(
            self.app.conversation.requests,
            [
                IncomingYandexRequest(
                    user_id="user-1",
                    session_id="sid",
                    message_id=7,
                    command="помощь",
                    utterance="помощь",
                )
            ],
        )

    def test_test_and_jev_endpoints(self):
        status, _, body = self.request("POST", "/test", {})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body), {"error": "empty command"})
        status, _, body = self.request(
            "POST", "/test/", {"command": "проверь"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"status": "started"})
        status, _, body = self.request("POST", "/jev", {"command": "привет"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"decision": {"intent": "task"}})

    def test_invalid_json_falls_back_to_yandex_handler(self):
        status, _, body = self.request(
            "POST", "/", None
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            self.app.conversation.requests,
            [
                IncomingYandexRequest(
                    user_id="anonymous",
                    session_id=None,
                    message_id=None,
                    command="",
                    utterance="",
                )
            ],
        )


class FakeMetrics:
    def __init__(self):
        self.calls = []

    def summary(self, days=7):
        self.calls.append(days)
        return {"total": days, "errors": 0, "by_path": {}}


class GuardWebTests(unittest.TestCase):
    def setUp(self):
        self.app = StubApplication()
        self.settings = Settings(
            webhook_skill_id="skill-1",
            webhook_verify_skill_id=True,
            webhook_rate_limit_per_min=60,
            webhook_rate_limit_burst=5,
            debug_endpoints_allow_remote=False,
        )
        self.app.guard = RequestGuard(self.settings)
        self.app.metrics = FakeMetrics()
        self.app.telegram_available = True
        self.app.memory_enabled = True
        self.app.metrics_enabled = True
        self.app.scheduler_running = True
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

    def url(self, path="/"):
        return f"http://127.0.0.1:{self.port}{path}"

    def request(self, method="GET", path="/", payload=None, headers=None):
        data = None
        all_headers = dict(headers or {})
        if payload is not None:
            data = json.dumps(payload).encode()
            all_headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            self.url(path),
            data=data,
            method=method,
            headers=all_headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                body = resp.read()
                return resp.status, body
        except urllib.error.HTTPError as exc:
            body = exc.read()
            exc.close()
            return exc.code, body

    def payload(self, command="помощь", user_id="u1", message_id=1):
        return {
            "session": {
                "skill_id": "skill-1",
                "session_id": "sid",
                "message_id": message_id,
                "user": {"user_id": user_id},
            },
            "request": {
                "command": command,
                "original_utterance": command,
            },
        }

    def test_health_extra_fields(self):
        status, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["yandex_configured"])
        self.assertTrue(payload["direct_configured"])
        self.assertTrue(payload["telegram_configured"])
        self.assertTrue(payload["memory_enabled"])
        self.assertTrue(payload["metrics_enabled"])
        self.assertTrue(payload["scheduler_running"])
        self.assertIn("ts", payload)

    def test_stats_endpoint_days_and_empty(self):
        status, body = self.request("GET", "/stats")
        self.assertEqual(status, 200)
        self.assertEqual(
            json.loads(body),
            {
                "status": "ok",
                "days": 7,
                "summary": {"total": 7, "errors": 0, "by_path": {}},
            },
        )
        status, body = self.request("GET", "/stats?days=3")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["days"], 3)
        self.assertEqual(json.loads(body)["summary"]["total"], 3)
        status, body = self.request("GET", "/stats?days=bad")
        self.assertEqual(json.loads(body)["days"], 7)
        self.assertEqual(self.app.metrics.calls, [7, 3, 7])

        self.app.metrics = None
        status, body = self.request("GET", "/stats/")
        self.assertEqual(status, 200)
        self.assertEqual(
            json.loads(body), {"status": "ok", "days": 7, "summary": {}}
        )

    def test_stats_debug_guard_denies_forwarded_request(self):
        status, body = self.request(
            "GET", "/stats", headers={"X-Forwarded-For": "1.2.3.4"}
        )
        self.assertEqual(status, 403)
        self.assertEqual(
            json.loads(body), {"error": "debug endpoints are local only"}
        )

    def test_webhook_guard_rejects_wrong_skill(self):
        payload = self.payload()
        payload["session"]["skill_id"] = "wrong"
        status, body = self.request("POST", "/", payload)
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body), {"error": "forbidden skill"})
        self.assertEqual(self.app.conversation.requests, [])

    def test_webhook_guard_allows_valid_request(self):
        status, body = self.request("POST", "/", self.payload())
        self.assertEqual(status, 200)
        self.assertEqual(
            json.loads(body)["response"]["text"], "привет от навыка"
        )
        self.assertEqual(len(self.app.conversation.requests), 1)

    def test_webhook_guard_rate_limit(self):
        self.app.guard = RequestGuard(
            Settings(
                webhook_skill_id="skill-1",
                webhook_verify_skill_id=True,
                webhook_rate_limit_per_min=60,
                webhook_rate_limit_burst=1,
            )
        )
        status, _ = self.request("POST", "/", self.payload(message_id=1))
        self.assertEqual(status, 200)
        status, body = self.request(
            "POST", "/", self.payload(message_id=2)
        )
        self.assertEqual(status, 429)
        self.assertEqual(
            json.loads(body), {"error": "rate limit exceeded"}
        )
        self.assertEqual(len(self.app.conversation.requests), 1)

    def test_debug_endpoints_reject_forwarded_requests(self):
        headers = {"X-Forwarded-For": "1.2.3.4"}
        status, body = self.request(
            "POST", "/test", {"command": "проверь"}, headers=headers
        )
        self.assertEqual(status, 403)
        self.assertEqual(
            json.loads(body), {"error": "debug endpoints are local only"}
        )
        status, body = self.request(
            "POST", "/jev", {"command": "привет"}, headers=headers
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.app.conversation.test_requests, [])
        self.assertEqual(self.app.conversation.jev_requests, [])

        status, body = self.request("POST", "/test", {"command": "проверь"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"status": "started"})
        self.assertEqual(len(self.app.conversation.test_requests), 1)


if __name__ == "__main__":
    unittest.main()
