"""A throwaway repository to update from."""

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

POSIX = os.name == "posix" and shutil.which("bash") and shutil.which("git")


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
