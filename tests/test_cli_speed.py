"""The command line stays quick: slow modules load only when a command needs them."""

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from matrix_alice.cli import main
from matrix_alice.node import control

SOURCE = Path(__file__).resolve().parents[1] / "src"
DOCKERFILE = SOURCE.parent / "deploy" / "docker" / "Dockerfile"


def loaded_by(statement: str) -> set:
    result = subprocess.run(
        [sys.executable, "-c", f"import sys\n{statement}\nprint('\\n'.join(sys.modules))"],
        env={**os.environ, "PYTHONPATH": str(SOURCE)},
        capture_output=True, text=True, check=True,
    )
    return set(result.stdout.split())


class StartupImportTests(unittest.TestCase):
    def test_starting_the_cli_does_not_load_the_application(self):
        loaded = loaded_by("import matrix_alice.cli\nmatrix_alice.cli.build_parser()")
        for module in ("matrix_alice.config", "matrix_alice.services.control.console",
                       "matrix_alice.services.miniapp", "http.client"):
            self.assertNotIn(module, loaded)

    def test_forwarding_from_a_node_does_not_load_the_http_stack(self):
        loaded = loaded_by("import matrix_alice.node.agent, matrix_alice.node.control")
        self.assertNotIn("urllib.request", loaded)
        self.assertNotIn("http.client", loaded)

    def test_the_server_image_ships_compiled_code(self):
        self.assertIn("compileall", DOCKERFILE.read_text(encoding="utf-8"))


class LazyImportErrorTests(unittest.TestCase):
    def test_a_missing_token_is_explained(self):
        errors = io.StringIO()
        with patch("matrix_alice.terminal_commands.load_settings") as settings, \
                contextlib.redirect_stderr(errors):
            settings.return_value.cli_token = ""
            self.assertEqual(main(["--local", "runtime", "status"]), 1)
        self.assertIn("MATRIX_CLI_TOKEN", errors.getvalue())
        self.assertNotIn("http", errors.getvalue())


@unittest.skipIf(os.name == "nt", "Windows' OpenSSH cannot share a connection")
class SshReuseTests(unittest.TestCase):
    def home(self, ssh_folder=True, name="h"):
        directory = tempfile.TemporaryDirectory(dir="/tmp")  # socket paths must be short
        self.addCleanup(directory.cleanup)
        home = Path(directory.name) / name
        (home / ".ssh" if ssh_folder else home).mkdir(parents=True)
        environment = patch.dict(os.environ, {"HOME": str(home), "MATRIX_SSH_REUSE": ""})
        environment.start()
        self.addCleanup(environment.stop)

    def ssh_words(self):
        with patch("matrix_alice.node.control.subprocess.run") as ssh:
            ssh.return_value.returncode = 0
            control.forward("matrix-main", ["status"])
            return ssh.call_args.args[0]

    def test_forwarded_commands_share_one_login(self):
        self.home()
        words = self.ssh_words()
        self.assertIn("ControlMaster=auto", words)
        self.assertLess(words.index("ControlMaster=auto"), words.index("--"))

    def test_it_can_be_turned_off(self):
        self.home()
        with patch.dict(os.environ, {"MATRIX_SSH_REUSE": "0"}):
            self.assertNotIn("ControlMaster=auto", self.ssh_words())

    def test_it_is_left_out_where_the_socket_could_not_be_made(self):
        self.home(ssh_folder=False)
        self.assertNotIn("ControlMaster=auto", self.ssh_words())
        self.home(name="h" * 90)
        self.assertNotIn("ControlMaster=auto", self.ssh_words())


if __name__ == "__main__":
    unittest.main()
