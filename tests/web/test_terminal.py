"""Tests for the local owner CLI boundary and shared runtime operations."""

import json
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

from matrix_alice.bootstrap import build_application
from matrix_alice.config import Settings
from matrix_alice.integrations.http.terminal import CLI_PATH, request
from matrix_alice.node.agent import Agent
from matrix_alice.web.http.api import handle
from matrix_alice.web.http.server import create_server


class TerminalAPITests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        data = Path(temp.name)
        self.data = data
        self.app = build_application(Settings(
            storage_path=str(data / "matrix.sqlite3"),
            cli_token="test-owner-token",
            api_token="test-extension-token",
            opencode_base_url="",
            opencode_password="unused-test-password",
            weather_city="off",
            opencode_go_base_url="",
            telegram_bridge_enabled=False,
            telegram_bot_token_path="",
            telegram_chat_id_path="",
            yandex_x_token_path="",
        ))
        self.addCleanup(self.app.db.close)
        self.server = create_server(self.app, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self._close_server)

    def _close_server(self):
        if self.thread.is_alive():
            self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()

    def call(self, verb, **args):
        return request(self.port, self.app.settings.cli_token, verb, args)

    def test_headless_task_round_trip(self):
        self.assertIsNone(self.app.miniapp)
        self.assertEqual(self.call("task.add", text="CLI test")[:1], (200,))
        status, result = self.call("screen", name="today")
        self.assertEqual(status, 200)
        self.assertIn("CLI test", json.dumps(result))
        self.assertEqual(self.call("task.done", id=9999)[0], 422)

    def test_extension_credentials_and_forwarded_requests_are_rejected(self):
        self.assertEqual(request(self.port, "test-extension-token", "runtime.status", {})[0], 401)
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("POST", CLI_PATH, b"{}", {
            "Authorization": "Bearer test-owner-token", "X-Forwarded-For": "127.0.0.1",
        })
        self.assertEqual(conn.getresponse().status, 403)

    def test_non_loopback_request_does_not_read_body(self):
        read = Mock(side_effect=AssertionError("body read"))
        status, _ = handle(SimpleNamespace(settings=self.app.settings), CLI_PATH, {},
                           "192.168.0.10", read)
        self.assertEqual(status, 403)
        read.assert_not_called()

    def test_text_command_returns_notes_and_export(self):
        self.assertEqual(self.call("note.add", text="CLI export test")[0], 200)
        status, result = self.call("command", name="notes", words=["list"])
        self.assertEqual(status, 200)
        self.assertIn("CLI export test", result["text"])
        status, result = self.call("command", name="export", words=["notes", "json"])
        self.assertEqual(status, 200)
        self.assertIn("CLI export test", result["files"][0]["text"])

    def test_new_chat_resets_the_headless_agent_session(self):
        user = self.app.terminal.owner()
        session = self.app.brain._session(user)
        session.history.append({"role": "user", "content": "previous conversation"})
        self.assertEqual(self.call("chat.new"), (200, {"ok": True, "say": "new conversation"}))
        self.assertEqual(session.history, [])

    def test_node_pair_and_list(self):
        self.assertEqual(self.call("nodes.list"), (200, {"ok": True, "nodes": []}))
        status, result = self.call("nodes.pair")
        self.assertEqual(status, 200)
        node = Agent(self.data / "node")
        node.join(f"http://127.0.0.1:{self.port}", result["code"], "test-node")
        self.assertEqual(self.call("nodes.list")[1]["nodes"][0]["status"], "pending")
        self.assertEqual(self.call("nodes.approve", name="test-node")[0], 200)
        self.assertEqual(self.call("nodes.list")[1]["nodes"][0]["status"], "approved")
        self.assertEqual(self.call("nodes.remove", name="test-node")[0], 200)

    def test_shutdown_only_uses_the_stop_endpoint(self):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("POST", CLI_PATH, b'{"verb":"runtime.stop"}', {
            "Authorization": "Bearer test-owner-token",
        })
        self.assertEqual(conn.getresponse().status, 400)
        self.assertEqual(self.call("runtime.status")[0], 200)
        self.assertEqual(self.call("runtime.stop"), (200, {"ok": True, "status": "stopping"}))
        self.thread.join(timeout=5)
        self.assertFalse(self.thread.is_alive())
