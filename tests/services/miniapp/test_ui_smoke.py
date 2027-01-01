"""Run the dependency-free Mini App DOM smoke script with Node when present."""

from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path

_SMOKE = Path(__file__).with_name("ui_smoke.mjs")
_ROOT = Path(__file__).resolve().parents[3]


class MiniappUiSmokeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_miniapp_agent_ui_smoke(self):
        node = shutil.which("node")
        result = subprocess.run(
            [node, str(_SMOKE)],
            cwd=str(_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(
            result.returncode,
            0,
            result.stderr or result.stdout,
        )
        self.assertIn("UI smoke checks passed", result.stdout)


if __name__ == "__main__":
    unittest.main()
