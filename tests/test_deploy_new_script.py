import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "deploy_new.sh"


class DeployNewTransportTests(unittest.TestCase):
    def setUp(self):
        source = SCRIPT.read_text(encoding="utf-8")
        start = source.index("\nremote() {")
        end = source.index('\nif [ "$DEPLOY_LOCAL" != "0" ]', start)
        self.remote_function = source[start:end]

    def run_function(self, commands, *, local, stdin=""):
        env = os.environ.copy()
        env.update(DEPLOY_LOCAL=local, VPS_NEW="root@example.invalid")
        return subprocess.run(
            ["bash", "-c", self.remote_function + "\n" + commands],
            input=stdin,
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )

    def test_local_transport_supports_commands_arguments_and_stdin(self):
        result = self.run_function(
            """remote bash -s -- 'argument with spaces' <<'REMOTE'
printf 'argv=%s\\n' "$1"
REMOTE
remote "printf 'shell=%s\\n' ok"
remote cat
""",
            local="1",
            stdin="streamed input\n",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout, "argv=argument with spaces\nshell=ok\nstreamed input\n"
        )

    def test_local_transport_propagates_exit_status(self):
        result = self.run_function('remote "exit 23"', local="1")
        self.assertEqual(result.returncode, 23)

    def test_default_transport_passes_arguments_to_ssh(self):
        result = self.run_function(
            """ssh() { printf '<%s>\\n' "$@"; }
remote bash -s -- 'argument with spaces'
""",
            local="0",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout, "<root@example.invalid>\n<bash>\n<-s>\n<-->\n"
            "<argument with spaces>\n",
        )

    def test_ssh_transport_preserves_command_stdin_and_failure(self):
        result = self.run_function(
            """ssh() {
  printf 'target=%s\\ncommand=%s\\n' "$1" "$2"
  cat
  return 19
}
remote "cat > /not/a/real/path"
""",
            local="0",
            stdin="archive bytes\n",
        )
        self.assertEqual(result.returncode, 19)
        self.assertEqual(
            result.stdout,
            "target=root@example.invalid\ncommand=cat > /not/a/real/path\n"
            "archive bytes\n",
        )

    def test_invalid_mode_fails_before_deployment(self):
        env = os.environ.copy()
        env["DEPLOY_LOCAL"] = "invalid"
        result = subprocess.run(
            [str(SCRIPT)], text=True, capture_output=True, env=env, check=False
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DEPLOY_LOCAL must be 0 or 1", result.stderr)
        self.assertNotIn("syntax check", result.stdout)

    def test_local_mode_rejects_non_root_before_deployment(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_id = Path(tmp) / "id"
            fake_id.write_text("#!/bin/sh\nprintf '1000\\n'\n", encoding="utf-8")
            fake_id.chmod(0o755)
            env = os.environ.copy()
            env.update(DEPLOY_LOCAL="1", PATH=tmp + os.pathsep + env["PATH"])
            result = subprocess.run(
                [str(SCRIPT)], text=True, capture_output=True, env=env, check=False
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("local deployment requires root", result.stderr)
        self.assertNotIn("syntax check", result.stdout)


if __name__ == "__main__":
    unittest.main()
