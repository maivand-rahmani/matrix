"""A node's owner commands use SSH while its worker commands stay local."""

import contextlib
import io
import json
import os
import plistlib
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from matrix_alice.cli import main
from matrix_alice.node.agent import Agent
from matrix_alice.node.control import forward


class NodeCLITests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        environment = patch.dict(os.environ, {"MATRIX_NODE_DIR": directory.name, "MATRIX_CLI_LOCAL": ""})
        environment.start()
        self.addCleanup(environment.stop)
        (self.directory / "config.json").write_text(
            json.dumps({"server": "https://matrix.example.test", "name": "node-a"}), encoding="utf-8",
        )

    def test_paired_node_does_not_read_local_state_for_owner_commands(self):
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            self.assertEqual(main(["status"]), 2)
        self.assertIn("matrix node main USER@HOST", output.getvalue())

    def test_configured_node_routes_owner_commands_and_keeps_worker_status_local(self):
        agent = Agent()
        agent.set_main_ssh("owner@matrix-main")
        with patch("matrix_alice.node.control.forward", return_value=7) as remote:
            self.assertEqual(main(["screen", "today", "--json"]), 7)
            remote.assert_called_once_with("owner@matrix-main", ["screen", "today", "--json"], tty=False)
            remote.reset_mock()
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(["node", "status", "--json"]), 0)
                self.assertIn("node-a", output.getvalue())
            remote.assert_not_called()

    def test_remote_args_are_quoted_and_exit_status_is_preserved(self):
        words = ["chat", "text with a quote and $(printf surprise) '"]
        with patch("matrix_alice.node.control.subprocess.run") as ssh:
            ssh.return_value.returncode = 23
            self.assertEqual(forward("matrix-main", words), 23)
            invocation = ssh.call_args.args[0]
            self.assertEqual(invocation[:2], ["ssh", "-T"])
            self.assertEqual(invocation[-3:-1], ["--", "matrix-main"])
            self.assertIn(shlex.join(words), invocation[-1])
            with self.assertRaises(ValueError):
                forward("-ProxyCommand=bad", words)


class NodeConnectTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = patch.dict(os.environ, {
            "MATRIX_NODE_DIR": directory.name, "MATRIX_CLI_LOCAL": "",
            "MATRIX_LANG": "en", "MATRIX_NONINTERACTIVE": "",
        })
        environment.start()
        self.addCleanup(environment.stop)

    def test_invitation_with_ssh_can_be_pasted_once_and_requires_ssh_consent(self):
        from matrix_alice.node.connect import invitation

        code = invitation("https://matrix.example.test", "ABCDEFG234", "owner@main")
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch("sys.stdin.isatty", return_value=True), \
                patch("builtins.input", side_effect=[code, "yes"]) as read, \
                patch.object(Agent, "_send", return_value={"token": "test-token"}) as send:
            self.assertEqual(main(["node", "connect", "--name", "laptop", "--join-only"]), 0)
        self.assertIn("matrix node pair", output.getvalue())
        self.assertIn("matrix node approve laptop", output.getvalue())
        self.assertEqual(read.call_count, 2)
        self.assertEqual(send.call_args.args[0], "https://matrix.example.test")
        self.assertEqual(send.call_args.args[3]["code"], "ABCDEFG234")
        self.assertEqual(Agent().main_ssh(), "owner@main")

    def test_bare_code_asks_for_an_address_and_registered_device_starts_without_prompting(self):
        with contextlib.redirect_stdout(io.StringIO()), patch("sys.stdin.isatty", return_value=True), \
                patch("builtins.input", side_effect=["ABCDEFG234", "https://matrix.example.test"]) as read, \
                patch.object(Agent, "_send", return_value={"token": "test-token"}):
            self.assertEqual(main(["node", "connect", "--join-only"]), 0)
            self.assertIn("address", read.call_args.args[0])
        with contextlib.redirect_stdout(io.StringIO()), patch("builtins.input") as read, \
                patch.object(Agent, "run") as worker:
            self.assertEqual(main(["node", "connect"]), 0)
            read.assert_not_called()
            worker.assert_called_once_with()

    def test_pair_prints_a_copyable_invitation(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch(
            "matrix_alice.terminal_commands.load_settings"
        ) as settings, patch(
            "matrix_alice.terminal_commands.request", return_value=(200, {"code": "ABCDEFG234"})
        ):
            settings.return_value.cli_token = "test-owner-token"
            self.assertEqual(main(["node", "pair", "--invite", "https://matrix.example.test"]), 0)
        self.assertEqual(output.getvalue().strip(), "https://matrix.example.test#matrix-node=ABCDEFG234")


class NodeBackgroundServiceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        environment = patch.dict(os.environ, {"MATRIX_NODE_DIR": directory.name, "MATRIX_CLI_LOCAL": ""})
        environment.start()
        self.addCleanup(environment.stop)

    def test_linux_background_service_writes_a_user_unit_and_restarts_it(self):
        from matrix_alice.node import service

        done = subprocess.CompletedProcess([], 0, "", "")
        folder = self.directory / "node"
        with patch.object(service.sys, "platform", "linux"), \
                patch("pathlib.Path.home", return_value=self.directory), \
                patch.object(service.shutil, "which", return_value="/bin/systemctl"), \
                patch.object(service.subprocess, "run", return_value=done) as run:
            messages = service.start(folder)
        unit = self.directory / ".config/systemd/user/matrix-node.service"
        text = unit.read_text(encoding="utf-8")
        # A unit file doubles the backslashes of a Windows path.
        self.assertIn(f'ExecStart="{service._escape_unit(sys.executable)}" -m matrix_alice node run', text)
        self.assertIn(f"MATRIX_NODE_DIR={service._escape_unit(str(folder))}", text)
        calls = [call.args[0] for call in run.call_args_list]
        self.assertIn(["systemctl", "--user", "daemon-reload"], calls)
        self.assertIn(["systemctl", "--user", "enable", "matrix-node.service"], calls)
        self.assertIn(["systemctl", "--user", "restart", "matrix-node.service"], calls)
        self.assertIn("runs in the background", "\n".join(messages))

    def test_macos_background_service_writes_a_launch_agent(self):
        from matrix_alice.node import service

        done = subprocess.CompletedProcess([], 0, "", "")
        folder = self.directory / "node"
        with patch.object(service.sys, "platform", "darwin"), \
                patch("pathlib.Path.home", return_value=self.directory), \
                patch.object(service.os, "getuid", return_value=501, create=True), \
                patch.object(service.subprocess, "run", return_value=done) as run:
            service.start(folder)
        plist = self.directory / "Library/LaunchAgents/matrix.node.plist"
        data = plistlib.loads(plist.read_bytes())
        self.assertEqual(data["Label"], "matrix.node")
        self.assertEqual(
            data["ProgramArguments"], [sys.executable, "-m", "matrix_alice", "node", "run"],
        )
        self.assertEqual(data["EnvironmentVariables"]["MATRIX_NODE_DIR"], str(folder))
        self.assertEqual(data["StandardOutPath"], str(folder / "node.log"))
        calls = [call.args[0] for call in run.call_args_list]
        self.assertIn(["launchctl", "bootstrap", "gui/501", str(plist)], calls)

    def test_node_run_background_uses_the_service_instead_of_foreground(self):
        (self.directory / "config.json").write_text(
            json.dumps({"server": "https://matrix.example.test", "token": "test-token"}),
            encoding="utf-8",
        )
        output = io.StringIO()
        with contextlib.redirect_stdout(output), \
                patch("matrix_alice.node.service.start",
                      return_value=["The node runs in the background."]) as start, \
                patch.object(Agent, "run") as foreground:
            self.assertEqual(main(["node", "run", "--background"]), 0)
        start.assert_called_once_with(self.directory)
        foreground.assert_not_called()
        self.assertIn("runs in the background", output.getvalue())

    def test_node_run_stop_stops_the_background_service(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), \
                patch("matrix_alice.node.service.stop",
                      return_value=["The background node service was stopped."]) as stop, \
                patch.object(Agent, "run") as foreground:
            self.assertEqual(main(["node", "run", "--stop"]), 0)
        stop.assert_called_once_with()
        foreground.assert_not_called()
