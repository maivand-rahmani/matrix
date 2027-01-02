"""Updating a server: the scripts, the health checks and the news."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import subprocess
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from matrix_alice.config import load_settings
from matrix_alice.services.updates.server import ServerTarget
from matrix_alice.update_commands import AUTO_SCRIPT, SERVER_SCRIPT

from .repo import POSIX, Upstream, git


class HealthHandler(BaseHTTPRequestHandler):
    code: Path

    def do_GET(self):
        sick = "sick" in self.code.read_text(encoding="utf-8")
        self.send_response(503 if sick else 200)
        self.end_headers()

    def log_message(self, *args):
        pass


class ServerCase(Upstream):
    """A stand-in server: a checkout, and fake system commands."""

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


@unittest.skipUnless(POSIX, "the server script runs on Linux and macOS")
class ServerRollbackTests(ServerCase):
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


class ServerSettingsTests(unittest.TestCase):
    def test_the_source_of_updates_is_a_setting(self):
        with patch.dict(os.environ, {"MATRIX_REPO": "/srv/mirror", "MATRIX_REF": "stable"}):
            settings = load_settings()
        self.assertEqual((settings.update_repository, settings.update_ref),
                         ("/srv/mirror", "stable"))
        with patch.dict(os.environ, {"MATRIX_REPO": "", "MATRIX_REF": ""}):
            settings = load_settings()
        self.assertEqual(settings.update_ref, "main")
        self.assertIn("matrix.git", settings.update_repository)

    def test_the_script_is_given_the_configured_source(self):
        target = ServerTarget(Path("/nowhere"), repository="/srv/mirror", ref="stable")
        answer = '{"current":"a","upstream":"b","data":"/srv/data"}'
        done = subprocess.CompletedProcess([], 0, answer, "")
        with patch.dict(os.environ, {"MATRIX_REPO": "/elsewhere"}), \
                patch("subprocess.run", return_value=done) as ran:
            self.assertEqual(target.versions(), ("a", "b"))
        env = ran.call_args.kwargs["env"]
        self.assertEqual((env["MATRIX_REPO"], env["MATRIX_REF"]), ("/srv/mirror", "stable"))
        self.assertEqual(target.data, "/srv/data")


class ServerNewsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.target = ServerTarget(self.data, repository="r", ref="main")
        self.target.data = str(self.data)

    def test_news_is_left_in_the_data_folder(self):
        self.target.notify({"status": "updated", "commit": "abc"})
        notice = json.loads((self.data / "update-notice.json").read_text(encoding="utf-8"))
        self.assertEqual((notice["result"], notice["commit"]), ("updated", "abc"))

    def test_news_is_written_as_root_when_this_user_may_not(self):
        with patch.object(Path, "write_text", side_effect=PermissionError), \
                patch("subprocess.run") as ran:
            self.target.notify({"status": "updated", "commit": "abc"})
        written = ran.call_args_list[0]
        self.assertEqual(written.args[0][:3], ["sudo", "-n", "tee"])
        self.assertIn('"updated"', written.kwargs["input"])


@unittest.skipUnless(POSIX, "the server script runs on Linux and macOS")
class DataFolderTests(ServerCase):
    """Where the running server will look for the updater's news."""

    def data_of(self, folder, **extra):
        env = {
            "PATH": f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(self.root), "MATRIX_REPO": str(self.upstream),
            "MATRIX_DIR": str(folder), "MATRIX_JSON": "1",
            "MATRIX_ENV_FILE": str(self.root / "matrix.env"), **extra,
        }
        checked = subprocess.run(
            ["bash", str(SERVER_SCRIPT), "check"], env=env, text=True,
            capture_output=True, timeout=120, check=False,
        )
        self.assertEqual(checked.returncode, 0, checked.stderr)
        return json.loads(checked.stdout)["data"]

    def test_a_service_reads_beside_its_database(self):
        folder = self.clone("server")
        self.service(folder)
        self.assertEqual(self.data_of(folder), "/root/.cache/matrix-alice")
        (self.root / "matrix.env").write_text(
            'MATRIX_DB_PATH="/var/lib/matrix/m.sqlite3"\n', encoding="utf-8")
        self.assertEqual(self.data_of(folder), "/var/lib/matrix")

    def test_a_container_reads_from_its_data_folder(self):
        folder = self.docker_server(replaces_container=False)
        self.assertEqual(self.data_of(folder), f"{folder}/data")


if __name__ == "__main__":
    unittest.main()
