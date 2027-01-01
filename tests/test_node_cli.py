"""A node's owner commands use SSH while its worker commands stay local."""

import contextlib
import io
import json
import os
from pathlib import Path
import shlex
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
            self.assertEqual(invocation[:4], ["ssh", "-T", "--", "matrix-main"])
            self.assertIn(shlex.join(words), invocation[4])
            with self.assertRaises(ValueError):
                forward("-ProxyCommand=bad", words)
