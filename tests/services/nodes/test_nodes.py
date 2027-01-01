"""A real device agent talking to the real HTTP server on this machine."""

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from matrix_alice.core.nodes import (
    JOB_CANCELLED,
    JOB_DONE,
    JOB_QUEUED,
    JOB_SENT,
    NODE_PROTOCOL,
    OPENCODE,
    private_address,
)
from matrix_alice.integrations.storage import NodeStore, SqliteDatabase
from matrix_alice.node.agent import (
    Agent,
    Runner,
    directory_preview,
    node_info,
    offered,
    safe_server,
)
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

    def test_agent_announces_protocol_opencode_dir_and_long_poll(self):
        self.join(opencode=True)
        config = self.agent.load()
        config["allow"]["opencode_dir"] = str(self.shared)
        (self.agent.folder / "config.json").write_text(
            json.dumps(config), encoding="utf-8"
        )
        self.assertEqual(self.agent.step(), "pending")
        self.nodes.approve("laptop")
        answer = self.agent._step(wait=0.05)
        self.assertIs(answer.get("long_poll"), True)
        self.assertEqual(answer.get("jobs"), [])
        node = self.nodes.get("laptop")
        self.assertEqual(self.nodes.protocol(node), NODE_PROTOCOL)
        self.assertEqual(node.info.get("opencode_dir"), str(self.shared))
        self.assertTrue(self.nodes.supports_protocol(node))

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


class DeviceProtocolTest(unittest.TestCase):
    def test_node_info_announces_protocol_and_configured_directory(self):
        with mock.patch(
            "matrix_alice.node.agent.system_info",
            side_effect=lambda: {"system": "x"},
        ):
            info = node_info({"opencode_dir": "/Users/me/work"})
            default = node_info({})
        self.assertEqual(info["protocol"], str(NODE_PROTOCOL))
        self.assertEqual(info["opencode_dir"], "/Users/me/work")
        self.assertEqual(info["system"], "x")
        self.assertEqual(default["protocol"], str(NODE_PROTOCOL))
        self.assertEqual(default["opencode_dir"], str(Path.home()))

    def test_directory_preview_lists_folders_and_suggests_missing_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "App").mkdir()
            (root / "notes.txt").write_text("x", encoding="utf-8")
            allow = {"opencode_dir": str(root)}
            exact = directory_preview(allow, "")
            self.assertEqual(exact["path"], str(root))
            self.assertEqual(exact["directory"], str(root))
            self.assertTrue(exact["exists"])
            self.assertEqual(
                [item["name"] for item in exact["entries"]], ["App", "docs"]
            )
            self.assertEqual(exact["suggestions"], [])
            for entry in exact["entries"]:
                self.assertTrue(Path(entry["path"]).is_dir())

            missing = directory_preview(allow, str(root / "do"))
            self.assertEqual(missing["path"], str(root / "do"))
            self.assertEqual(missing["directory"], str(root))
            self.assertFalse(missing["exists"])
            self.assertEqual(
                missing["suggestions"],
                [{"name": "docs", "path": str(root / "docs")}],
            )
            self.assertEqual(
                [item["name"] for item in missing["entries"]], ["App", "docs"]
            )

            folded = directory_preview(allow, str(root / "a"))
            self.assertEqual(
                folded["suggestions"], [{"name": "App", "path": str(root / "App")}]
            )
            deep = directory_preview(allow, str(root / "docs" / "missing" / "x"))
            self.assertEqual(deep["directory"], str(root / "docs"))
            self.assertFalse(deep["exists"])
            self.assertEqual(deep["suggestions"], [])

        for raw in ("relative/path", 123, ["/tmp"]):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    directory_preview({"opencode_dir": "/tmp"}, raw)

    def test_runner_opencode_lists_and_builds_exact_run_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sub").mkdir()
            cancelled = threading.Event()
            allow = {"opencode": True, "opencode_dir": str(root)}

            ok, text, _ = Runner(allow).run(
                OPENCODE, {"action": "list", "path": str(root)},
                timeout=10, cancelled=cancelled,
            )
            self.assertTrue(ok)
            listed = json.loads(text)
            self.assertTrue(listed["exists"])
            self.assertEqual(listed["entries"][0]["name"], "sub")

            with mock.patch.object(
                Runner, "_process", return_value=(True, "done", None)
            ) as processed:
                result = Runner(allow).run(
                    OPENCODE,
                    {
                        "task": "build it",
                        "directory": str(root / "sub"),
                        "model": "opencode-go/model",
                        "variant": "high",
                        "agent": "build",
                    },
                    timeout=10,
                    cancelled=cancelled,
                )
            self.assertEqual(result, (True, "done", None))
            processed.assert_called_once_with(
                [
                    "opencode", "run", "--model", "opencode-go/model#high",
                    "--agent", "build", "build it",
                ],
                str(root / "sub"),
                10,
                cancelled,
            )

            with mock.patch.object(
                Runner, "_process", return_value=(True, "done", None)
            ) as processed:
                Runner(allow).run(
                    OPENCODE, {"task": "-not-an-option", "agent": "plan"},
                    timeout=10, cancelled=cancelled,
                )
            self.assertEqual(
                processed.call_args.args[0],
                ["opencode", "run", "--agent", "plan", "--", "-not-an-option"],
            )
            self.assertEqual(processed.call_args.args[1], str(root))

            failures = [
                ({"task": "x", "variant": "high"}, "variant requires a model"),
                ({"task": "x", "model": "-bad"}, "invalid model"),
                ({"task": "x", "model": "p/m", "variant": "bad#x"}, "invalid variant"),
                ({"task": "x", "model": "p/m", "agent": "--bad"}, "invalid agent"),
                ({"task": "x", "model": "p/m\nnext"}, "invalid model"),
                ({"task": "x", "directory": "relative"}, "give a full path"),
                ({"task": "x", "directory": str(root / "missing")},
                 "working directory does not exist"),
                ({"task": "x", "directory": 7}, "folder path must be text"),
                ({"task": "x", "action": "wat"}, "unknown opencode action"),
            ]
            for args, expected in failures:
                with self.subTest(args=args):
                    with mock.patch.object(Runner, "_process") as processed:
                        ok, message, _ = Runner(allow).run(
                            OPENCODE, args, timeout=10, cancelled=cancelled
                        )
                    self.assertFalse(ok)
                    self.assertEqual(message, expected)
                    self.assertEqual(processed.call_count, 0)

            self.assertFalse(
                Runner({"opencode": False}).run(
                    OPENCODE, {"task": "x"}, timeout=10, cancelled=cancelled
                )[0]
            )


class NodeServiceProtocolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = SqliteDatabase(str(Path(self.tmp.name) / "nodes.db"))
        self.addCleanup(self.db.close)
        self.clock = Clock()
        self.clock.now = time.time()
        self.events = []
        self.service = NodeService(
            NodeStore(self.db),
            publish=lambda type, subject="", payload=None, **kw: self.events.append((type, payload, kw)),
            clock=self.clock,
        )

    def register(self, name, *, protocol="2", caps=("system.info", "opencode"),
                 approve=True, directory="/Users/me/work"):
        code = self.service.create_pairing()
        self.service.register(code, name, "linux", list(caps))
        if approve:
            self.service.approve(name)
        node = self.service.get(name)
        self.service.poll(
            node,
            capabilities=list(caps),
            info={"protocol": protocol, "opencode_dir": directory},
        )
        return self.service.get(name)

    def test_only_approved_supported_opencode_nodes_are_offered(self):
        self.register("laptop", directory="/Users/me/work")
        self.register("oldnode", protocol="1")
        self.register("plain", caps=("system.info",))
        self.register("pending", approve=False)
        self.register("disabled")
        self.service.allow("disabled", OPENCODE, False)
        names = [node.name for node in self.service.opencode_nodes()]
        self.assertEqual(names, ["laptop"])
        self.assertEqual(
            [node.name for node in self.service.outdated_opencode_nodes()],
            ["oldnode"],
        )
        node = self.service.get("laptop")
        self.assertEqual(self.service.protocol(node), NODE_PROTOCOL)
        self.assertTrue(self.service.supports_protocol(node))
        self.assertFalse(self.service.supports_protocol(self.service.get("oldnode")))
        self.assertTrue(self.service.supports_protocol(self.service.get("plain")))
        self.assertTrue(self.service.supports_protocol(self.service.get("pending")))
        self.assertNotIn(
            "pending", [node.name for node in self.service.opencode_nodes()]
        )

    def test_long_poll_wakes_on_job_submit_and_on_cancel(self):
        node = self.register("laptop")
        caps = ["system.info", "opencode"]
        info = {"protocol": "2", "opencode_dir": "/Users/me/work"}
        answer = {}
        started = threading.Event()

        def wait_for_job():
            started.set()
            answer["poll"] = self.service.poll(node, wait=5.0)

        thread = threading.Thread(target=wait_for_job)
        thread.start()
        self.assertTrue(started.wait(2))
        time.sleep(0.05)
        started_at = time.monotonic()
        job_id = self.service.submit(
            OPENCODE, {"action": "list", "path": "/Users/me/work"}, node="laptop"
        )
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - started_at, 2)
        self.assertEqual([job["id"] for job in answer["poll"]["jobs"]], [job_id])
        self.assertNotIn("long_poll", answer["poll"])

        delivered = self.service.poll(node, capabilities=caps, info=info)
        self.assertEqual(delivered["jobs"], [])
        self.assertEqual(self.service.job(job_id).status, JOB_SENT)

        cancelled = {}

        def wait_for_cancel():
            cancelled["poll"] = self.service.poll(
                node, running=[job_id], wait=5.0
            )

        thread = threading.Thread(target=wait_for_cancel)
        thread.start()
        time.sleep(0.05)
        self.assertTrue(self.service.cancel(job_id))
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(cancelled["poll"]["cancel"], [job_id])
        self.assertEqual(self.service.job(job_id).status, JOB_SENT)
        self.assertTrue(self.service.job(job_id).cancel)

    def test_long_poll_times_out_and_node_removal_wakes_it(self):
        node = self.register("laptop")
        started_at = time.monotonic()
        timed = self.service.poll(node, wait=0.05)
        self.assertIs(timed.get("long_poll"), True)
        self.assertEqual(timed["jobs"], [])
        self.assertEqual(timed["cancel"], [])
        self.assertLess(time.monotonic() - started_at, 2)

        waiting = {}
        thread = threading.Thread(
            target=lambda: waiting.setdefault(
                "poll", self.service.poll(node, wait=5.0)
            )
        )
        thread.start()
        time.sleep(0.05)
        self.service.remove("laptop")
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(waiting["poll"]["status"], "revoked")
        self.assertEqual(waiting["poll"]["jobs"], [])
        self.assertNotIn("long_poll", waiting["poll"])

    def test_wait_for_job_and_finished_callback(self):
        calls, errors = [], []
        seen = {}

        def callback(job_id):
            calls.append(job_id)
            seen["job"] = self.service.job(job_id)

        self.service.on_job_finished = callback
        node = self.register("laptop")
        queued = self.service.submit(
            OPENCODE, {"action": "list", "path": "/Users/me/work"}, node="laptop"
        )
        timed = self.service.wait_for_job(queued, timeout=0.05)
        self.assertEqual(timed.status, JOB_QUEUED)
        self.assertIsNone(self.service.wait_for_job("bad", timeout=0.01))
        self.assertIsNone(self.service.wait_for_job(None, timeout=0.01))
        self.assertIsNone(self.service.wait_for_job(99999, timeout=0.01))

        delivered = self.service.poll(node)
        self.assertEqual([job["id"] for job in delivered["jobs"]], [queued])
        self.assertTrue(self.service.result(node, queued, True, "ok"))
        self.assertEqual(calls, [queued])
        self.assertEqual(seen["job"].status, JOB_DONE)
        self.assertIn("node.job.finished", [t for t, _, _ in self.events])

        queued_cancel = self.service.submit(
            OPENCODE, {"action": "list", "path": "/Users/me/work"}, node="laptop"
        )
        self.assertTrue(self.service.cancel(queued_cancel))
        self.assertEqual(calls, [queued, queued_cancel])
        self.assertEqual(seen["job"].status, JOB_CANCELLED)

        def fail(job_id):
            errors.append(job_id)
            raise RuntimeError("boom")

        self.service.on_job_finished = fail
        failing = self.service.submit(
            OPENCODE, {"action": "list", "path": "/Users/me/work"}, node="laptop"
        )
        self.service.poll(node)
        self.assertTrue(self.service.result(node, failing, False, "bad"))
        self.assertEqual(errors, [failing])
        self.assertEqual(self.service.job(failing).status, "failed")

        done = {}
        waiting = self.service.submit(
            OPENCODE, {"action": "list", "path": "/Users/me/work"}, node="laptop"
        )

        def waiter():
            done["job"] = self.service.wait_for_job(waiting, timeout=5.0)

        thread = threading.Thread(target=waiter)
        thread.start()
        time.sleep(0.05)
        self.service.poll(node)
        self.service.result(node, waiting, True, "ready")
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(done["job"].status, JOB_DONE)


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
