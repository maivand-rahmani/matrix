"""A real device agent talking to the real HTTP server on this machine."""

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from matrix_alice.core.nodes import private_address
from matrix_alice.integrations.storage import NodeStore, SqliteDatabase
from matrix_alice.node.agent import Agent, Runner, offered, safe_server
from matrix_alice.services.nodes import NodeError, NodeService
from matrix_alice.web.http import create_server
from matrix_alice.web.http.api import local_only


class Clock:
    now = time.time()

    def __call__(self):
        return self.now


class NodeFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.db = SqliteDatabase(str(root / "m.db"))
        self.events = []
        self.clock = Clock()
        self.nodes = NodeService(
            NodeStore(self.db),
            artifacts_dir=str(root / "artifacts"),
            publish=lambda type, subject="", payload=None, **kw: self.events.append((type, payload, kw)),
            clock=self.clock,
        )
        app = SimpleNamespace(
            settings=SimpleNamespace(nodes_allow_public=False, api_token=""),
            nodes=self.nodes,
        )
        self.server = create_server(app, "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.shared = root / "shared"
        self.shared.mkdir()
        (self.shared / "note.txt").write_text("привет", encoding="utf-8")
        (root / "secret.txt").write_text("секрет", encoding="utf-8")
        self.agent = Agent(root / "node", log=lambda *_: None)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.db.close()
        self.tmp.cleanup()

    def join(self, **allow):
        self.agent.join(self.url, self.nodes.create_pairing(), "laptop")
        config = self.agent.load()
        config["allow"].update(allow)
        (self.agent.folder / "config.json").write_text(json.dumps(config), encoding="utf-8")

    def finished(self):
        return [p for t, p, _ in self.events if t == "node.job.finished"]

    def work_until(self, count):
        for _ in range(200):
            self.agent.step()
            if len(self.finished()) >= count:
                return
            time.sleep(0.02)
        self.fail("the job never finished")

    def test_a_device_does_nothing_until_approved_and_allowed_twice(self):
        self.join(read_folders=[str(self.shared)])
        self.assertEqual(self.agent.step(), "pending")
        with self.assertRaises(NodeError):
            self.nodes.submit("files.read", {"task": "x"})
        # Approval covers what the device offered, and it can be taken back.
        self.assertEqual(self.nodes.approve("laptop"), ["system.info", "files.read"])
        self.agent.step()
        self.nodes.allow("laptop", "files.read", False)
        with self.assertRaises(NodeError):
            self.nodes.submit("files.read", {"task": str(self.shared / "note.txt")})
        self.nodes.allow("laptop", "files.read")
        number = self.nodes.submit("files.read", {"task": str(self.shared / "note.txt")}, user_id="tg:1")
        self.work_until(1)
        self.assertEqual(self.finished()[0]["result"], "привет")
        self.assertEqual(self.nodes.store.job(number).status, "done")

        self.nodes.submit("files.read", {"task": str(self.shared / ".." / "secret.txt")})
        self.work_until(2)
        self.assertFalse(self.finished()[1]["ok"])
        self.assertNotIn("секрет", self.finished()[1]["result"])

        # Granted on the server but switched off on the device.
        self.nodes.allow("laptop", "shell")
        with self.assertRaises(NodeError):
            self.nodes.submit("shell", {"task": "echo 1"})
        self.nodes.allow("laptop", "shell", False)

        # Switched on at the device later: the server still waits for the user.
        self.agent.allow("shell")
        self.agent.step()
        offers = [p for t, p, _ in self.events if t == "node.offer"]
        self.assertEqual([p["capability"] for p in offers], ["shell"])
        with self.assertRaises(NodeError):
            self.nodes.submit("shell", {"task": "echo 1"})

    def test_shell_runs_when_both_sides_allow_and_a_job_waits_for_an_offline_device(self):
        self.join(shell=True)
        self.agent.step()
        self.nodes.approve("#1")
        self.clock.now += 1000  # offline
        self.assertEqual(self.nodes.describe()[0]["state"], "offline")
        self.nodes.submit("shell", {"task": "echo matrix"})
        self.work_until(1)
        self.assertEqual(self.finished()[0]["result"], "matrix")
        self.assertIn("node.online", [t for t, _, _ in self.events])

    def test_a_lost_change_is_not_repeated_and_a_code_works_once(self):
        self.join(shell=True)
        self.agent.step()
        self.nodes.approve("laptop")
        number = self.nodes.submit("shell", {"task": "echo once"})
        node = self.nodes.get("laptop")
        self.assertEqual(len(self.nodes.poll(node)["jobs"]), 1)
        self.clock.now += 60
        self.assertEqual(self.nodes.poll(node)["jobs"], [])
        self.assertEqual(self.nodes.store.job(number).status, "lost")

        code = self.nodes.create_pairing()
        self.nodes.register(code, "one", "linux", [])
        with self.assertRaises(NodeError):
            self.nodes.register(code, "two", "linux", [])

    def test_a_wrong_token_is_refused(self):
        self.join()
        config = self.agent.load()
        config["token"] = "wrong"
        (self.agent.folder / "config.json").write_text(json.dumps(config), encoding="utf-8")
        with self.assertRaises(RuntimeError) as caught:
            self.agent.step()
        self.assertIn("401", str(caught.exception))

    @unittest.skipUnless(os.name == "posix", "shell command differs")
    def test_a_command_can_be_cancelled(self):
        cancelled = threading.Event()
        threading.Timer(0.3, cancelled.set).start()
        started = time.monotonic()
        ok, text, _ = Runner({"shell": True}).run(
            "shell", {"task": "sleep 20"}, timeout=30, cancelled=cancelled
        )
        self.assertFalse(ok)
        self.assertIn("cancelled", text)
        self.assertLess(time.monotonic() - started, 10)


class ChatToolTest(unittest.TestCase):
    """The agent's tool waits for a device that is online and returns its output."""

    setUp = NodeFlowTest.setUp
    tearDown = NodeFlowTest.tearDown
    join = NodeFlowTest.join

    def test_the_output_comes_back_in_the_same_turn(self):
        from matrix_alice.core.brain.tools import ToolContext
        from matrix_alice.services.brain.toolbox.goals import _node_tools

        self.join(shell=True)
        self.agent.step()
        self.nodes.approve("laptop")
        self.agent.step()
        run = {t.name: t for t in _node_tools(self.nodes)}["run_on_node"].run
        stop = threading.Event()

        def device():
            while not stop.is_set():
                self.agent.step()
                time.sleep(0.05)

        thread = threading.Thread(target=device, daemon=True)
        thread.start()
        try:
            out = run(ToolContext(user_id="tg:1"), {"capability": "shell", "input": "echo здесь"})
        finally:
            stop.set()
            thread.join(5)
        self.assertIn("готово", out)
        self.assertIn("здесь", out)
        self.assertFalse(self.nodes.store.job(1).announce)  # not told a second time


class AddressRulesTest(unittest.TestCase):
    def test_plain_http_and_device_requests_stay_private(self):
        self.assertTrue(private_address("100.64.0.10"))
        self.assertFalse(private_address("8.8.8.8"))
        self.assertTrue(local_only("192.168.1.5", {}))
        self.assertFalse(local_only("127.0.0.1", {"X-Forwarded-For": "8.8.8.8"}))
        self.assertFalse(local_only("127.0.0.1", {"X-Forwarded-For": "10.0.0.1, 8.8.8.8"}))
        self.assertTrue(local_only("127.0.0.1", {"X-Forwarded-For": "100.64.0.10"}))
        self.assertEqual(safe_server("http://box.tail1.ts.net:8080/"), "http://box.tail1.ts.net:8080")
        with self.assertRaises(ValueError):
            safe_server("http://example.com", resolve=lambda *a: [(0, 0, 0, "", ("93.184.216.34", 0))])

    def test_a_new_device_offers_only_information(self):
        self.assertEqual(offered({}), ["system.info"])


if __name__ == "__main__":
    unittest.main()
