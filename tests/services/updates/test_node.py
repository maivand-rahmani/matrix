"""Updating a node's checkout, and taking a broken version out again."""

import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from matrix_alice.cli import build_parser
from matrix_alice.services.updates import node
from matrix_alice.services.updates.auto import Blocked, RolledBack

from .repo import POSIX, Upstream, git


@unittest.skipUnless(POSIX, "automatic updates run on Linux and macOS")
class CheckoutTargetTests(Upstream):
    """A stand-in program that starts, does not compile or does not run."""

    def setUp(self):
        super().setUp()
        self.commit({
            "src/matrix_alice/__init__.py": "", "src/matrix_alice/__main__.py": "print('ok')\n",
            ".gitignore": "__pycache__/\n",
        })
        self.checkout = self.clone()
        self.before = git(self.checkout, "rev-parse", "HEAD")
        self.target = node.CheckoutTarget(self.checkout, sleep=lambda seconds: None)

    def head(self):
        return git(self.checkout, "rev-parse", "HEAD")

    def test_a_working_version_is_installed(self):
        new = self.commit({"src/matrix_alice/extra.py": "A = 1\n"})
        self.assertEqual(self.target.versions(), (self.before, new))
        self.assertEqual(self.target.deploy(new), "updated")
        self.assertEqual(self.head(), new)

    def test_broken_versions_are_taken_out_again(self):
        for text, problem in (("def (:\n", "does not compile"),
                              ("raise SystemExit(1)\n", "does not start")):
            new = self.commit({"src/matrix_alice/__main__.py": text})
            self.target.versions()
            with self.assertRaisesRegex(RolledBack, problem):
                self.target.deploy(new)
            self.assertEqual(self.head(), self.before)

    def test_a_version_that_cannot_update_itself_is_refused(self):
        new = self.commit({"src/matrix_alice/__main__.py":
                           "import sys\nsys.exit('selftest' in sys.argv)\n"})
        self.target.versions()
        with self.assertRaisesRegex(RolledBack, "cannot update itself"):
            self.target.deploy(new)
        self.assertEqual(self.head(), self.before)

    def test_a_node_that_stops_after_restarting_gets_the_previous_version(self):
        new = self.commit({"src/matrix_alice/extra.py": "A = 1\n"})
        self.target.versions()
        with patch.object(node, "node_service", return_value={"restart": [], "status": []}), \
                patch.object(node, "running_pid", return_value=42), \
                patch.object(node, "restart_and_watch", side_effect=[False, True]) as restart:
            with self.assertRaisesRegex(RolledBack, "stopped right after starting"):
                self.target.deploy(new)
        self.assertEqual((self.head(), restart.call_count), (self.before, 2))

    def test_a_stopped_node_stays_stopped(self):
        new = self.commit({"src/matrix_alice/extra.py": "A = 1\n"})
        self.target.versions()
        with patch.object(node, "node_service", return_value={"restart": [], "status": []}), \
                patch.object(node, "running_pid", return_value=0), \
                patch.object(node, "restart_and_watch") as restart:
            self.assertEqual(self.target.deploy(new), "updated")
        restart.assert_not_called()

    def test_local_changes_are_not_touched(self):
        new = self.commit({"src/matrix_alice/extra.py": "A = 1\n"})
        self.target.versions()
        (self.checkout / "src/matrix_alice/__main__.py").write_text("# mine\n", encoding="utf-8")
        with self.assertRaisesRegex(Blocked, "commit or stash"):
            self.target.deploy(new)
        self.assertEqual(self.head(), self.before)

    def test_own_commits_on_top_count_as_up_to_date(self):
        git(self.checkout, "config", "user.email", "test@example.invalid")
        git(self.checkout, "config", "user.name", "Matrix Test")
        git(self.checkout, "commit", "--allow-empty", "-m", "mine")
        installed, latest = self.target.versions()
        self.assertEqual(installed, latest)


class NodeNewsTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "automatic updates run on Linux and macOS")
    def test_trouble_is_published_with_a_command_the_cli_accepts(self):
        target = node.CheckoutTarget(Path("/nowhere"))
        with patch.object(node, "_run") as sent:
            target.notify({"status": "updated", "commit": "abc"})
            sent.assert_not_called()
            target.notify({"status": "rolled_back", "commit": "abc", "detail": "it did not start"})
        args = build_parser().parse_args(sent.call_args.args[0][3:])
        self.assertEqual(args.type, "update.rolled_back")
        self.assertIn("did not work", args.subject)


class ServiceStateTests(unittest.TestCase):
    def pid(self, output, code=0):
        result = subprocess.CompletedProcess([], code, output, "")
        with patch.object(node, "_run", return_value=result):
            return node.running_pid({"status": []})

    def test_systemd_and_launchd_answers_are_read(self):
        self.assertEqual(self.pid("MainPID=71\nActiveState=active\n"), 71)
        self.assertEqual(self.pid("MainPID=71\nActiveState=activating\n"), 0)
        self.assertEqual(self.pid("\tstate = running\n\tpid = 88\n"), 88)
        self.assertEqual(self.pid("\tstate = waiting\n"), 0)
        self.assertEqual(self.pid("", code=113), 0)


if __name__ == "__main__":
    unittest.main()
