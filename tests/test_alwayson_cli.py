import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class AlwaysOnCliTests(unittest.TestCase):
    def test_public_cli_persists_controls_and_never_resumes_after_off(self):
        with tempfile.TemporaryDirectory() as folder:
            env = dict(os.environ, HOME=folder, MATRIX_DB_PATH=str(Path(folder) / "matrix.db"))

            def run(*args):
                return subprocess.run(
                    [sys.executable, "-m", "matrix_alice", "--local", "alwayson", *args],
                    env=env, text=True, capture_output=True, timeout=15,
                )

            self.assertIn("настройка off;", run("status").stdout)
            self.assertIn("настройка on;", run("on").stdout)
            self.assertIn("настройка paused;", run("pause").stdout)
            self.assertIn("настройка on;", run("resume").stdout)
            self.assertIn("настройка off;", run("off").stdout)
            self.assertNotEqual(run("resume").returncode, 0)
            status = run("status")
            self.assertEqual(status.returncode, 0)
            self.assertIn("настройка off;", status.stdout)
            self.assertIn("unknown", status.stdout)


if __name__ == "__main__":
    unittest.main()
