import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from matrix_alice.integrations.http import HttpConnectionPool


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    seen = []

    def do_GET(self):
        type(self).seen.append(self.path)
        body = json.dumps({"path": self.path}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


class HttpPoolTests(unittest.TestCase):
    def setUp(self):
        _Handler.seen = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True
        )
        self.thread.start()
        self.pool = HttpConnectionPool(max_per_host=2, default_timeout=5)

    def tearDown(self):
        self.pool.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_keepalive_reuses_connection_and_parses_json(self):
        url = f"http://127.0.0.1:{self.port}/ping?x=1"
        first = self.pool.request("GET", url)
        second = self.pool.request("GET", url)
        self.assertEqual(first.status, 200)
        self.assertEqual(first.json(), {"path": "/ping?x=1"})
        self.assertEqual(second.json(), {"path": "/ping?x=1"})
        self.assertEqual(_Handler.seen, ["/ping?x=1", "/ping?x=1"])
        self.assertEqual(self.pool._origins[("http", "127.0.0.1", self.port)].connections.qsize(), 1)

    def test_warm_and_close(self):
        self.pool.warm(f"http://127.0.0.1:{self.port}/", count=2)
        origin = self.pool._origins[("http", "127.0.0.1", self.port)]
        self.assertEqual(origin.connections.qsize(), 2)
        self.assertEqual(self.pool.request("GET", f"http://127.0.0.1:{self.port}/").status, 200)
        self.pool.close()


if __name__ == "__main__":
    unittest.main()
