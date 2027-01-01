"""A local Git upstream exercises the updater without contacting GitHub."""

from argparse import Namespace
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from matrix_alice.update_commands import _checkout


@unittest.skipUnless(shutil.which("git"), "requires Git")
class CheckoutUpdateTests(unittest.TestCase):
    def git(self, folder, *args):
        return subprocess.check_output(
            ["git", "-C", str(folder), *args], text=True, stderr=subprocess.PIPE,
        ).strip()

    def test_check_then_fast_forward_a_clean_checkout(self):
        with TemporaryDirectory() as root:
            upstream = Path(root) / "upstream"
            checkout = Path(root) / "checkout"
            upstream.mkdir()
            self.git(upstream, "init", "-b", "main")
            self.git(upstream, "config", "user.email", "test@example.invalid")
            self.git(upstream, "config", "user.name", "Matrix Test")
            marker = upstream / "src/matrix_alice/cli.py"
            marker.parent.mkdir(parents=True)
            marker.write_text("# initial\n", encoding="utf-8")
            self.git(upstream, "add", ".")
            self.git(upstream, "commit", "-m", "Initial")
            self.git(upstream, "clone", str(upstream), str(checkout))

            marker.write_text("# update\n", encoding="utf-8")
            self.git(upstream, "commit", "-am", "Update")
            check = _checkout(Namespace(apply=False), checkout)
            self.assertEqual(check["status"], "different")
            self.assertNotEqual(check["current"], check["upstream"])
            self.assertEqual(self.git(checkout, "rev-parse", "HEAD"), check["current"])

            local_marker = checkout / "src/matrix_alice/cli.py"
            local_marker.write_text("# local changes\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "commit or stash"):
                _checkout(Namespace(apply=True), checkout)
            self.git(checkout, "restore", str(local_marker.relative_to(checkout)))
            applied = _checkout(Namespace(apply=True), checkout)
            self.assertEqual(applied["status"], "updated")
            self.assertEqual(applied["current"], check["upstream"])
