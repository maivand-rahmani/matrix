"""A local Git upstream exercises the updater without contacting GitHub."""

from argparse import Namespace
import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from matrix_alice import installation
from matrix_alice.cli import build_parser
from matrix_alice.node.agent import Agent
from matrix_alice.update_commands import SERVER_SCRIPT, _checkout, _restart_node, run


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


class UpdateTargetTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        environment = patch.dict(os.environ, {"MATRIX_NODE_DIR": directory.name})
        environment.start()
        self.addCleanup(environment.stop)

    def args(self, *words):
        return build_parser().parse_args(["update", *words])

    def test_update_applies_unless_asked_only_to_check(self):
        with patch("matrix_alice.update_commands._local", return_value=0) as local:
            run(self.args())
            self.assertTrue(local.call_args.args[0].apply)
            run(self.args("--check"))
            self.assertFalse(local.call_args.args[0].apply)
            run(self.args("--apply"))
            self.assertTrue(local.call_args.args[0].apply)

    def test_main_sends_the_server_script_to_the_configured_destination(self):
        Agent().set_main_ssh("owner@main")
        for word in ("main", "remote", "server", "MAIN"):
            with patch("matrix_alice.node.control.run_script", return_value=0) as send, \
                    patch("matrix_alice.update_commands.print"):
                self.assertEqual(run(self.args(word, "--check")), 0)
            destination, script, arguments, _env = send.call_args.args
            self.assertEqual((destination, arguments), ("owner@main", ["check"]))
            self.assertIn("find_server", script)

    def test_main_without_a_destination_says_how_to_set_one(self):
        with patch("matrix_alice.installation.server_here", return_value=False), \
                patch("matrix_alice.installation.compose_checkout", return_value=False), \
                patch("sys.stdin.isatty", return_value=False):
            with self.assertRaisesRegex(ValueError, "matrix node main"):
                run(self.args("main"))

    def test_main_on_the_main_server_updates_in_place(self):
        with patch("matrix_alice.installation.server_here", return_value=True), \
                patch("matrix_alice.update_commands._local", return_value=0) as local:
            self.assertEqual(run(self.args("main")), 0)
        local.assert_called_once()

    def test_a_checkout_update_restarts_the_node_that_runs_it(self):
        repo = self.directory / "matrix"
        unit = self.directory / ".config/systemd/user/matrix-node.service"
        unit.parent.mkdir(parents=True)
        written = str(repo / "src").replace("\\", "\\\\")  # the way a unit file escapes it
        unit.write_text(f'Environment="PYTHONPATH={written}"\n', encoding="utf-8")
        with patch("pathlib.Path.home", return_value=self.directory), \
                patch("matrix_alice.update_commands._command") as command:
            self.assertEqual(_restart_node(repo), ["The background node was restarted."])
            command.assert_called_once_with("systemctl", "--user", "restart", "matrix-node.service")
            command.reset_mock()
            self.assertEqual(_restart_node(self.directory / "other"), [])
            command.assert_not_called()

    def test_an_up_to_date_checkout_still_restarts_the_node(self):
        current = {"mode": "checkout", "current": "a" * 40, "upstream": "a" * 40,
                   "status": "current"}
        with patch.object(installation, "compose_checkout", return_value=False), \
                patch.object(installation, "uses_system_unit", return_value=False), \
                patch("matrix_alice.update_commands._checkout", return_value=current), \
                patch("matrix_alice.update_commands._after_update",
                      return_value=["The background node was restarted."]) as after, \
                patch("matrix_alice.update_commands._show", return_value=0) as show:
            self.assertEqual(run(self.args("--repo", str(self.directory))), 0)
        after.assert_called_once_with(self.directory.resolve())
        self.assertEqual(show.call_args.args[2], ["The background node was restarted."])

    def test_check_does_not_restart_the_node(self):
        current = {"mode": "checkout", "current": "a" * 40, "upstream": "a" * 40,
                   "status": "current"}
        with patch.object(installation, "compose_checkout", return_value=False), \
                patch.object(installation, "uses_system_unit", return_value=False), \
                patch("matrix_alice.update_commands._checkout", return_value=current), \
                patch("matrix_alice.update_commands._after_update") as after, \
                patch("matrix_alice.update_commands._show", return_value=0) as show:
            self.assertEqual(run(self.args("--repo", str(self.directory), "--check")), 0)
        after.assert_not_called()
        self.assertEqual(show.call_args.args[2], [])


@unittest.skipUnless(os.name == "posix" and shutil.which("bash") and shutil.which("git"),
                     "the server script runs on Linux and macOS")
class ServerScriptTests(unittest.TestCase):
    """The script `matrix update main` runs, against a local upstream."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.upstream = self.root / "upstream"
        self.upstream.mkdir()
        self.git(self.upstream, "init", "-b", "main")
        self.git(self.upstream, "config", "user.email", "test@example.invalid")
        self.git(self.upstream, "config", "user.name", "Matrix Test")
        self.commit("# one\n")

    def git(self, folder, *args):
        return subprocess.check_output(
            ["git", "-C", str(folder), *args], text=True, stderr=subprocess.PIPE,
        ).strip()

    def commit(self, text):
        marker = self.upstream / "src/matrix_alice/cli.py"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(text, encoding="utf-8")
        self.git(self.upstream, "add", ".")
        self.git(self.upstream, "commit", "-m", text.strip("# \n"))

    def fake(self, name, body):
        """A stand-in system command for the script to find first on PATH."""
        command = self.root / "bin" / name
        command.parent.mkdir(exist_ok=True)
        command.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        command.chmod(0o755)

    def fake_service(self, folder):
        """A matrix-alice unit that dies on restart when the code says `broken`."""
        state = self.root / "state"
        state.write_text("active\n", encoding="utf-8")
        self.fake("sudo", 'exec "$@"')
        self.fake("systemctl", f"""
case "$1" in
  is-active) grep -qx active '{state}' ;;
  show) echo '{folder}' ;;
  restart)
    if grep -q broken '{folder}/src/matrix_alice/cli.py'; then
      echo failed > '{state}'; exit 1
    fi
    echo active > '{state}' ;;
esac""")
        return state

    def server_with_compose_files(self):
        folder = self.root / "server"
        self.git(self.root, "clone", str(self.upstream), str(folder))
        (folder / ".env").write_text("A=1\n", encoding="utf-8")
        (folder / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
        return folder

    def script(self, action, folder):
        env = {
            "PATH": f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}", "HOME": str(self.root),
            "MATRIX_REPO": str(self.upstream), "MATRIX_DIR": str(folder),
            "MATRIX_JSON": "1",
        }
        return subprocess.run(
            ["bash", str(SERVER_SCRIPT), action], env=env, text=True,
            capture_output=True, timeout=120, check=False,
        )

    def test_a_checkout_is_checked_then_fast_forwarded(self):
        folder = self.root / "server"
        self.git(self.root, "clone", str(self.upstream), str(folder))
        self.commit("# two\n")

        check = self.script("check", folder)
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertEqual(json.loads(check.stdout)["status"], "available")

        applied = self.script("apply", folder)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        result = json.loads(applied.stdout)
        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["current"], self.git(self.upstream, "rev-parse", "HEAD"))

    def test_local_changes_stop_it_with_a_way_out(self):
        folder = self.root / "server"
        self.git(self.root, "clone", str(self.upstream), str(folder))
        (folder / "src/matrix_alice/cli.py").write_text("# mine\n", encoding="utf-8")
        self.commit("# two\n")
        applied = self.script("apply", folder)
        self.assertEqual(applied.returncode, 1)
        self.assertIn("commit or stash", applied.stderr)

    def test_an_unknown_folder_is_refused(self):
        applied = self.script("apply", self.root / "nothing")
        self.assertEqual(applied.returncode, 1)
        self.assertIn("there is no Matrix", applied.stderr)

    def test_a_version_that_does_not_start_is_rolled_back_and_restarted(self):
        folder = self.root / "server"
        self.git(self.root, "clone", str(self.upstream), str(folder))
        before = self.git(folder, "rev-parse", "HEAD")
        state = self.fake_service(folder)
        self.commit("# broken\n")

        applied = self.script("apply", folder)
        self.assertEqual(applied.returncode, 1, applied.stderr)
        self.assertIn("the previous one is back", applied.stderr)
        self.assertEqual(self.git(folder, "rev-parse", "HEAD"), before)
        self.assertEqual(state.read_text(encoding="utf-8"), "active\n")

    def test_a_systemd_checkout_with_compose_files_is_not_taken_for_docker(self):
        folder = self.server_with_compose_files()
        self.fake_service(folder)
        self.fake("docker", "echo container-id")
        self.commit("# two\n")

        applied = self.script("apply", folder)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual(json.loads(applied.stdout)["mode"], "checkout")

    def test_compose_files_without_a_container_are_a_plain_checkout(self):
        folder = self.server_with_compose_files()
        self.fake("systemctl", "exit 3")
        self.fake("docker", "exit 0")
        self.commit("# two\n")

        applied = self.script("apply", folder)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual(json.loads(applied.stdout)["mode"], "checkout")
