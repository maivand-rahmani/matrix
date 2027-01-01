"""HTTP routing for the Mini App, on a local ephemeral server."""

import json
import threading
import unittest
import urllib.error
import urllib.request
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from matrix_alice.core.dialogue.models import SpokenReply
from matrix_alice.services.miniapp import assets as miniapp_assets
from matrix_alice.services.miniapp import service as miniapp
from matrix_alice.web.http import AliceHTTPServer

_STATIC = Path(miniapp_assets.__file__).with_name("static")


class StubConversation:
    def __init__(self):
        self.requests = []

    def handle_yandex(self, request):
        self.requests.append(request)
        return SpokenReply("ok", end_session=False)


class StubApplication:
    def __init__(self, app=None):
        self.conversation = StubConversation()
        self.yandex_available = False
        self.direct_available = False
        self.miniapp = app


class FakeMiniApp:
    def __init__(self, url="https://example.org/app", status=200, payload=None):
        self.url = url
        self.html = b"<html>mini app</html>"
        self.policy = "default-src 'none'; frame-ancestors https://web.telegram.org"
        self.status = status
        self.payload = payload if payload is not None else {"screen": "today"}
        self.calls = []

    def handle(self, raw):
        self.calls.append(raw)
        return self.status, self.payload


class MiniAppHandlerTests(unittest.TestCase):
    def setUp(self):
        self.app = StubApplication()
        self.logs = []
        self.log_patch = patch(
            "matrix_alice.web.http.handler.log",
            lambda *args, **kwargs: self.logs.append((args, kwargs)),
        )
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

    def request(self, method="GET", path="/", payload=None):
        data = None
        headers = {}
        if payload is not None:
            data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            method=method,
            headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as exc:
            body = exc.read()
            headers = exc.headers
            exc.close()
            return exc.code, headers, body

    def raw_request(self, method, target, payload=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest(method, target)
            headers = {}
            if payload is not None:
                headers["Content-Type"] = "application/json"
                headers["Content-Length"] = str(len(payload))
            for name, value in headers.items():
                conn.putheader(name, value)
            conn.endheaders(payload)
            response = conn.getresponse()
            body = response.read()
            return response.status, response.headers, body
        finally:
            conn.close()

    def assert_miniapp_headers(self, headers, content_type):
        self.assertEqual(headers["Content-Type"], content_type)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_disabled_api_rejects_without_reading_or_logging_body(self):
        marker = b"secret-marker-not-for-logs"
        payload = b'{"init":"' + marker + b'"}'
        for app in (None, FakeMiniApp(url="")):
            self.app.miniapp = app
            self.logs.clear()
            status, headers, body = self.request("POST", "/app/api", payload)
            self.assertEqual(status, 404)
            self.assertEqual(json.loads(body), {"error": "Mini App is off"})
            self.assert_miniapp_headers(headers, "application/json; charset=utf-8")
            self.assertEqual(headers.get("Connection"), "close")
            self.assertEqual(self.app.conversation.requests, [])
            if app is not None:
                self.assertEqual(app.calls, [])
            self.assertNotIn(marker.decode(), repr(self.logs))

    def test_enabled_get_serves_page_and_security_headers(self):
        app = FakeMiniApp()
        self.app.miniapp = app
        status, headers, body = self.request("GET", "/app")
        self.assertEqual(status, 200)
        self.assertEqual(body, app.html)
        self.assert_miniapp_headers(headers, "text/html; charset=utf-8")
        self.assertEqual(headers["Content-Security-Policy"], app.policy)

    def test_enabled_assets_serve_only_manifest_bytes_with_security_headers(self):
        app = FakeMiniApp()
        self.app.miniapp = app
        for name, content_type in (
            ("app/main.js", "text/javascript; charset=utf-8"),
            ("app/styles.css", "text/css; charset=utf-8"),
            ("shared/ui/kit.js", "text/javascript; charset=utf-8"),
        ):
            for prefix in (
                miniapp_assets.ASSET_PREFIX,
                miniapp_assets.VERSIONED_ASSET_PREFIX,
            ):
                with self.subTest(name=name, prefix=prefix):
                    status, headers, body = self.request(
                        "GET", prefix + name
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(body, (_STATIC / name).read_bytes())
                    if prefix == miniapp_assets.VERSIONED_ASSET_PREFIX:
                        self.assertEqual(
                            headers["Cache-Control"],
                            "public, max-age=31536000, immutable",
                        )
                    else:
                        self.assertEqual(headers["Cache-Control"], "no-store")
                    self.assertEqual(headers["Content-Type"], content_type)
                    self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                    self.assertEqual(headers["Referrer-Policy"], "no-referrer")
                    self.assertNotIn("Access-Control-Allow-Origin", headers)
                    self.assertNotIn("Content-Security-Policy", headers)
        self.assertEqual(app.calls, [])

    def test_asset_rejections_include_query_traversal_and_directories(self):
        self.app.miniapp = FakeMiniApp()
        targets = (
            "/app/assets/app/main.js?cache=1",
            "/app/assets/../index.html",
            "/app/assets/%2e%2e/index.html",
            "/app/assets/app/../app/main.js",
            "/app/assets/app/",
            "/app/assets/",
            "/app/assets",
            "/app/assets/index.html",
            "/app/assets/app//main.js",
            "/app/assets/app/missing.js",
        )
        for target in targets:
            with self.subTest(target=target):
                status, headers, body = self.raw_request("GET", target)
                self.assertEqual(status, 404)
                self.assertEqual(json.loads(body), {"error": "not_found"})
                self.assert_miniapp_headers(
                    headers, "application/json; charset=utf-8"
                )
        self.assertEqual(self.app.miniapp.calls, [])

    def test_asset_head_and_post_are_method_not_allowed_without_app_call(self):
        app = FakeMiniApp()
        self.app.miniapp = app
        self.logs.clear()
        marker = b"secret-marker-not-for-logs"
        status, headers, body = self.request(
            "POST", "/app/assets/app/main.js", marker
        )
        self.assertEqual(status, 405)
        self.assertEqual(json.loads(body), {"error": "method_not_allowed"})
        self.assert_miniapp_headers(headers, "application/json; charset=utf-8")
        self.assertEqual(headers.get("Connection"), "close")
        status, headers, body = self.request(
            "HEAD", "/app/assets/app/main.js"
        )
        self.assertEqual(status, 405)
        self.assertEqual(body, b"")
        self.assert_miniapp_headers(headers, "application/json; charset=utf-8")
        self.assertEqual(app.calls, [])
        self.assertNotIn(marker.decode(), repr(self.logs))

    def test_disabled_asset_requests_fail_closed_without_reading_body(self):
        marker = b"secret-marker-not-for-logs"
        payload = b'{"x":"' + marker + b'"}'
        for app in (None, FakeMiniApp(url="")):
            self.app.miniapp = app
            self.logs.clear()
            status, headers, body = self.request(
                "GET", "/app/assets/app/main.js"
            )
            self.assertEqual(status, 404)
            self.assertEqual(json.loads(body), {"error": "Mini App is off"})
            self.assert_miniapp_headers(
                headers, "application/json; charset=utf-8"
            )
            status, headers, body = self.request(
                "POST", "/app/assets/app/main.js", payload
            )
            self.assertEqual(status, 404)
            self.assertEqual(json.loads(body), {"error": "Mini App is off"})
            self.assertEqual(headers.get("Connection"), "close")
            self.assertNotIn(marker.decode(), repr(self.logs))

    def test_enabled_api_forwards_body_and_headers_without_logging_it(self):
        app = FakeMiniApp(payload={"screen": "today", "lang": "ru"})
        self.app.miniapp = app
        payload = b'{"init":"secret-marker-not-for-logs","screen":"today"}'
        status, headers, body = self.request("POST", "/app/api", payload)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"screen": "today", "lang": "ru"})
        self.assertEqual(app.calls, [payload])
        self.assert_miniapp_headers(headers, "application/json; charset=utf-8")
        self.assertEqual(self.app.conversation.requests, [])
        self.assertNotIn("secret-marker-not-for-logs", repr(self.logs))

    def test_api_passes_app_refusal_status_through(self):
        app = FakeMiniApp(status=403, payload={"error": "owner"})
        self.app.miniapp = app
        status, headers, body = self.request("POST", "/app/api", b"{}")
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body), {"error": "owner"})
        self.assert_miniapp_headers(headers, "application/json; charset=utf-8")
        self.assertEqual(app.calls, [b"{}"])

    def test_oversized_api_body_is_rejected_without_calling_app(self):
        app = FakeMiniApp()
        self.app.miniapp = app
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("POST", "/app/api")
            conn.putheader("Content-Length", str(miniapp.MAX_BODY + 1))
            conn.endheaders()
            response = conn.getresponse()
            body = response.read()
            self.assertEqual(response.status, 413)
            self.assertEqual(json.loads(body), {"error": "too_large"})
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            self.assertEqual(response.getheader("Connection"), "close")
        finally:
            conn.close()
        self.assertEqual(app.calls, [])


if __name__ == "__main__":
    unittest.main()
