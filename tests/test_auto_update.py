"""Automatic updates: what is installed, what is refused, what is rolled back."""

from argparse import Namespace
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
import shutil
import subprocess
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from matrix_alice.cli import build_parser
from matrix_alice.core.updates import MAX_FAILURES, github_slug, next_step, tests_state
from matrix_alice.integrations.system import schedule
from matrix_alice.services.events import EventBus, UpdateNoticeSource
from matrix_alice.services.updates import node
from matrix_alice.services.updates.auto import (
    Blocked, RolledBack, State, UpdateError, commit_tests, run_once,
)
from matrix_alice.update_commands import AUTO_SCRIPT, SERVER_SCRIPT, parse, run

POSIX = os.name == "posix" and shutil.which("bash") and shutil.which("git")


def check(status="completed", conclusion="success", app="github-actions"):
    return {"status": status, "conclusion": conclusion, "app": {"slug": app}}


class DecisionTests(unittest.TestCase):
    def test_only_finished_successful_actions_runs_pass(self):
        self.assertEqual(tests_state([check(), check(conclusion="skipped")]), "passed")
        self.assertEqual(tests_state([check(), check("in_progress", None)]), "running")
        self.assertEqual(tests_state([check("queued", None), check(conclusion="failure")]), "failed")
        self.assertEqual(tests_state([check(conclusion="cancelled")]), "failed")
        self.assertEqual(tests_state([]), "missing")
        # Another app's green mark does not stand in for the tests.
        self.assertEqual(tests_state([check(app="vercel")]), "missing")

    def test_repository_names_come_from_any_github_address(self):
        for url in ("https://github.com/owner/name.git", "git@github.com:owner/name.git",
                    "ssh://git@github.com/owner/name", "https://github.com/owner/name/"):
            self.assertEqual(github_slug(url), "owner/name")
        self.assertIsNone(github_slug("/srv/mirror/matrix"))

    def test_a_commit_that_keeps_failing_is_left_alone(self):
        self.assertEqual(next_step("a", "a", {}), "current")
        self.assertEqual(next_step("a", "b", {"b": MAX_FAILURES - 1}), "update")
        self.assertEqual(next_step("a", "b", {"b": MAX_FAILURES}), "given_up")

    def test_unreadable_test_results_do_not_pass(self):
        class Client:
            def get(self, path):
                raise RuntimeError("GitHub HTTP 403")

        url = "https://github.com/owner/name.git"
        self.assertEqual(commit_tests(url, "a" * 40, client=Client()), "unknown")


class FakeTarget:
    repository = "https://github.com/owner/name.git"

    def __init__(self, outcome=None):
        self.installed, self.latest = "old", "new"
        self.outcome = outcome
        self.deployed, self.told, self.moved = [], [], []

    def versions(self):
        return self.installed, self.latest

    def deploy(self, commit):
        self.deployed.append(commit)
        if self.outcome:
            raise self.outcome
        self.installed = commit
        return "updated"

    def settled(self, commit):
        self.moved.append(commit)

    def notify(self, result):
        self.told.append(result["status"])


@unittest.skipIf(os.name == "nt", "automatic updates run on Linux and macOS")
class RunTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)

    def once(self, target, tests="passed"):
        return run_once(target, self.home, checks=lambda repository, commit: tests)

    def test_a_tested_version_is_installed_once(self):
        target = FakeTarget()
        self.assertEqual(self.once(target)["status"], "updated")
        self.assertEqual(self.once(target)["status"], "current")
        self.assertEqual((target.deployed, target.told, target.moved), (["new"], ["updated"], ["new"]))

    def test_nothing_is_installed_before_its_tests_pass(self):
        for state in ("running", "failed", "missing", "unknown"):
            target = FakeTarget()
            self.assertEqual(self.once(target, state)["status"], "waiting")
            self.assertEqual(target.deployed, [])

    def test_a_rolled_back_version_is_not_tried_again(self):
        target = FakeTarget(RolledBack("it did not start"))
        self.assertEqual(self.once(target)["status"], "rolled_back")
        self.assertEqual(self.once(target)["status"], "gave_up")
        self.assertEqual(target.deployed, ["new"])
        target.latest, target.outcome = "newer", None
        self.assertEqual(self.once(target)["status"], "updated")

    def test_other_failures_are_retried_a_few_times(self):
        target = FakeTarget(UpdateError("no network"))
        statuses = [self.once(target)["status"] for _ in range(MAX_FAILURES + 1)]
        self.assertEqual(statuses, ["failed"] * (MAX_FAILURES - 1) + ["gave_up"] * 2)
        self.assertEqual(len(target.deployed), MAX_FAILURES)
        self.assertEqual(target.told, ["gave_up"])

    def test_a_blocked_installation_is_reported_once_and_keeps_trying(self):
        target = FakeTarget(Blocked("commit or stash your changes"))
        for _ in range(MAX_FAILURES + 1):
            self.assertEqual(self.once(target)["status"], "blocked")
        self.assertEqual(target.told, ["blocked"])

    def test_two_runs_do_not_update_at_the_same_time(self):
        target = FakeTarget()
        with State(self.home).lock() as held:
            self.assertTrue(held)
            self.assertEqual(self.once(target)["status"], "busy")
        self.assertEqual(target.deployed, [])


def git(folder, *args):
    return subprocess.check_output(
        ["git", "-C", str(folder), *args], text=True, stderr=subprocess.PIPE,
    ).strip()


class Upstream(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.upstream = self.root / "upstream"
        self.upstream.mkdir()
        git(self.upstream, "init", "-b", "main")
        git(self.upstream, "config", "user.email", "test@example.invalid")
        git(self.upstream, "config", "user.name", "Matrix Test")

    def commit(self, files: dict) -> str:
        for name, text in files.items():
            path = self.upstream / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        git(self.upstream, "add", ".")
        git(self.upstream, "commit", "--allow-empty", "-m", "change")
        return git(self.upstream, "rev-parse", "HEAD")

    def clone(self, name="checkout") -> Path:
        folder = self.root / name
        git(self.root, "clone", "--quiet", str(self.upstream), str(folder))
        return folder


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


class HealthHandler(BaseHTTPRequestHandler):
    code: Path

    def do_GET(self):
        sick = "sick" in self.code.read_text(encoding="utf-8")
        self.send_response(503 if sick else 200)
        self.end_headers()

    def log_message(self, *args):
        pass


@unittest.skipUnless(POSIX, "the server script runs on Linux and macOS")
class ServerRollbackTests(Upstream):
    def setUp(self):
        super().setUp()
        self.first = self.commit({"src/matrix_alice/cli.py": "# one\n"})

    def fake(self, name, body):
        command = self.root / "bin" / name
        command.parent.mkdir(exist_ok=True)
        command.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        command.chmod(0o755)

    def script(self, folder, **extra):
        env = {
            "PATH": f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}", "HOME": str(self.root),
            "MATRIX_REPO": str(self.upstream), "MATRIX_DIR": str(folder), "MATRIX_JSON": "1",
            "MATRIX_HEALTH_URL": "http://127.0.0.1:9", "MATRIX_HEALTH_WAIT": "2",
            "MATRIX_SETTLE": "0", **extra,
        }
        return subprocess.run(
            ["bash", str(SERVER_SCRIPT), "apply"], env=env, text=True,
            capture_output=True, timeout=120, check=False,
        )

    def service(self, folder):
        self.fake("sudo", 'exec "$@"')
        self.fake("systemctl", f"""
case "$1" in
  show) echo '{folder}' ;;
  *) exit 0 ;;
esac""")

    def serve(self, folder) -> str:
        handler = type("Handler", (HealthHandler,), {"code": folder / "src/matrix_alice/cli.py"})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def test_a_version_that_stops_answering_is_rolled_back(self):
        folder = self.clone("server")
        self.service(folder)
        url = self.serve(folder)
        self.commit({"src/matrix_alice/cli.py": "# sick\n"})
        applied = self.script(folder, MATRIX_HEALTH_URL=url)
        self.assertEqual(applied.returncode, 3, applied.stderr)
        self.assertEqual(git(folder, "rev-parse", "HEAD"), self.first)

    def test_a_pinned_commit_is_installed_and_nothing_newer(self):
        folder = self.clone("server")
        tested = self.commit({"src/matrix_alice/cli.py": "# two\n"})
        self.commit({"src/matrix_alice/cli.py": "# three, not tested yet\n"})
        applied = self.script(folder, MATRIX_COMMIT=tested)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual(git(folder, "rev-parse", "HEAD"), tested)
        again = self.script(folder, MATRIX_COMMIT=self.first)
        self.assertEqual(json.loads(again.stdout)["status"], "current")
        self.assertEqual(git(folder, "rev-parse", "HEAD"), tested)

    def docker_server(self, *, replaces_container: bool) -> Path:
        container = self.root / "container"
        container.write_text("1\n", encoding="utf-8")
        replace = f"echo x >> '{container}'" if replaces_container else "true"
        # The installer stand-in fails on broken code, before or after switching.
        self.first = self.commit({"install.sh": f"""#!/usr/bin/env bash
if grep -q broken "$(dirname "$0")/src/matrix_alice/cli.py"; then {replace}; exit 1; fi
{replace}
""", "compose.yaml": "services: {}\n", ".gitignore": ".env\n"})
        folder = self.clone("server")
        (folder / ".env").write_text("A=1\n", encoding="utf-8")
        self.fake("systemctl", "exit 3")
        self.fake("docker", f"wc -l < '{container}'")
        self.commit({"src/matrix_alice/cli.py": "# broken\n"})
        return folder

    def test_a_container_that_does_not_come_up_is_replaced_by_the_previous_one(self):
        folder = self.docker_server(replaces_container=True)
        applied = self.script(folder)
        self.assertEqual(applied.returncode, 3, applied.stderr)
        self.assertIn("the previous one is back", applied.stderr)
        self.assertEqual(git(folder, "rev-parse", "HEAD"), self.first)

    def test_a_failed_build_leaves_the_running_container_alone(self):
        folder = self.docker_server(replaces_container=False)
        applied = self.script(folder)
        self.assertEqual(applied.returncode, 1, applied.stderr)
        self.assertIn("still running", applied.stderr)
        self.assertEqual(git(folder, "rev-parse", "HEAD"), self.first)


@unittest.skipUnless(POSIX, "the server script runs on Linux and macOS")
class AutoScriptTests(unittest.TestCase):
    def test_a_server_never_set_up_says_how_to_start(self):
        with TemporaryDirectory() as home:
            result = subprocess.run(
                ["bash", str(AUTO_SCRIPT), "status"], capture_output=True, text=True,
                env={"PATH": os.environ["PATH"], "HOME": home, "MATRIX_AUTO_HOME": home},
                timeout=60, check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("matrix update main auto on", result.stdout)


class CommandTests(unittest.TestCase):
    def test_words_say_where_and_what(self):
        self.assertEqual(parse([]), ("here", None))
        self.assertEqual(parse(["main"]), ("main", None))
        self.assertEqual(parse(["auto"]), ("here", "status"))
        self.assertEqual(parse(["remote", "auto", "on"]), ("remote", "on"))
        self.assertEqual(parse(["auto", "disable"]), ("here", "off"))
        for words in (["mian"], ["auto", "maybe"], ["main", "auto", "on", "now"]):
            with self.assertRaisesRegex(ValueError, "auto on"):
                parse(words)

    def test_main_auto_is_sent_to_the_main_server(self):
        args = build_parser().parse_args(["update", "main", "auto", "on"])
        with patch("matrix_alice.update_commands._main_server", return_value="owner@main"), \
                patch("matrix_alice.node.control.run_script", return_value=0) as send:
            self.assertEqual(run(args), 0)
        destination, script, arguments, _env = send.call_args.args
        self.assertEqual((destination, arguments), ("owner@main", ["on"]))
        self.assertIn("update auto", script)

    def test_status_says_how_to_turn_it_on(self):
        with TemporaryDirectory() as home:
            output = io.StringIO()
            with patch.dict(os.environ, {"MATRIX_AUTO_HOME": home}), \
                    patch.object(schedule, "installed", return_value=None), \
                    patch("matrix_alice.installation.server_here", return_value=False), \
                    patch("matrix_alice.installation.compose_checkout", return_value=False), \
                    contextlib.redirect_stdout(output):
                args = build_parser().parse_args(["update", "auto", "--json"])
                self.assertEqual(run(args), 0)
        self.assertEqual(json.loads(output.getvalue())["enabled"], False)


@unittest.skipIf(os.name == "nt", "automatic updates run on Linux and macOS")
class ScheduleTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.commands = []

    def run_command(self, command, text=None):
        self.commands.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    def test_a_systemd_timer_is_written_and_removed(self):
        with patch("pathlib.Path.home", return_value=self.home), \
                patch.object(schedule, "_run", self.run_command), \
                patch.object(schedule, "_is_root", return_value=False), \
                patch.object(schedule.sys, "platform", "linux"), \
                patch.object(schedule.shutil, "which",
                             side_effect=lambda name: None if name == "crontab" else name):
            kind = schedule.install(["/py thon", "-m", "x"], {"A": "50%"}, self.home / "log")
            units = self.home / ".config/systemd/user"
            service = (units / "matrix-update.service").read_text(encoding="utf-8")
            self.assertEqual((kind, schedule.installed()), ("systemd timer", "systemd timer"))
            self.assertIn('ExecStart="/py thon" "-m" "x"', service)
            self.assertIn('Environment="A=50%%"', service)
            self.assertIn("OnUnitActiveSec=15min",
                          (units / "matrix-update.timer").read_text(encoding="utf-8"))
            self.assertTrue(schedule.remove())
            self.assertIsNone(schedule.installed())

    def test_cron_keeps_other_lines(self):
        table = ["0 1 * * * backup"]
        with patch.object(schedule, "_crontab", lambda: list(table)), \
                patch.object(schedule, "_write_crontab",
                             lambda lines: table.__setitem__(slice(None), lines)), \
                patch.object(schedule.sys, "platform", "freebsd"), \
                patch.object(schedule.shutil, "which", return_value="/usr/bin/crontab"):
            for _ in range(2):
                self.assertEqual(
                    schedule.install(["run", "it"], {"A": "b c"}, self.home / "log"), "cron")
            self.assertEqual(len(table), 2)
            self.assertIn("*/15 * * * * env 'A=b c' run it >>", table[1])
            self.assertTrue(schedule.remove())
        self.assertEqual(table, ["0 1 * * * backup"])


class NoticeTests(unittest.TestCase):
    def test_news_from_the_server_updater_is_published_once(self):
        class Store:
            keys = []

            def add(self, event):
                if event.key in self.keys:
                    return 0
                self.keys.append(event.key)
                self.event = event
                return len(self.keys)

        with TemporaryDirectory() as root:
            path = Path(root) / "update-notice.json"
            store = Store()
            source = UpdateNoticeSource(path, EventBus(store))
            self.assertEqual(source.poll(), 0)
            path.write_text(json.dumps(
                {"result": "rolled_back", "commit": "abc", "text": "Matrix server: went back"},
            ), encoding="utf-8")
            self.assertEqual((source.poll(), source.poll()), (1, 0))
            self.assertEqual(store.event.type, "update.rolled_back")


if __name__ == "__main__":
    unittest.main()
