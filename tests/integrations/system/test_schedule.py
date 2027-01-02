"""Writing and removing the updater's timer."""

import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from matrix_alice.integrations.system import schedule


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


if __name__ == "__main__":
    unittest.main()
