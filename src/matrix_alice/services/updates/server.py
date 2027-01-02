"""Update the server on this computer with ``update_server.sh``.

The script deploys, checks the health and rolls back; this only decides which
commit it gets. The updater runs from its own clone, which follows the
versions that deployed successfully, so it updates itself too.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from ...integrations.system.git import git
from .auto import Blocked, RolledBack, UpdateError, describe
from .node import verify

SCRIPT = "src/matrix_alice/templates/update_server.sh"
#: The script's exit status when it put the previous version back.
ROLLED_BACK = 3


def _reason(log: str, code: int) -> str:
    errors = [line[len("error: "):] for line in log.splitlines() if line.startswith("error: ")]
    return errors[-1] if errors else f"the update script ended with exit code {code}"


def _publish(path: Path, text: str) -> None:
    """Write a file the server can read, as root when this user may not."""
    try:
        path.write_text(text, encoding="utf-8")
        path.chmod(0o644)
    except PermissionError:
        subprocess.run(
            ["sudo", "-n", "tee", str(path)], input=text, text=True,
            stdout=subprocess.DEVNULL, timeout=30, check=True,
        )
        subprocess.run(["sudo", "-n", "chmod", "644", str(path)], timeout=30, check=True)


class ServerTarget:
    def __init__(self, home: Path, *, repository: str, ref: str):
        self.home = Path(home)
        self.repo = self.home / "repo"
        self.repository = repository
        self.ref = ref
        self.data = ""  # where the running server reads the updater's news

    def _script(self, script: Path, action: str, commit: str = "") -> tuple[int, dict, str]:
        env = {
            **os.environ, "MATRIX_REPO": self.repository, "MATRIX_REF": self.ref,
            "MATRIX_JSON": "1", "MATRIX_NONINTERACTIVE": "1",
        }
        env.pop("MATRIX_COMMIT", None)
        env.pop("MATRIX_FORCE", None)
        if commit:
            env["MATRIX_COMMIT"] = commit
        try:
            done = subprocess.run(
                ["bash", str(script), action], env=env, stdin=subprocess.DEVNULL,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=1800, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise UpdateError(f"the update script did not finish: {type(exc).__name__}") from exc
        print(done.stderr, end="", file=sys.stderr)
        try:
            answer = json.loads(done.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            answer = {}
        return done.returncode, answer, done.stderr

    def check(self) -> dict:
        """What is installed, where, and what the repository has."""
        code, answer, log = self._script(self.repo / SCRIPT, "check")
        if code or "upstream" not in answer:
            raise UpdateError(_reason(log, code))
        self.data = answer.get("data", "")
        return answer

    def versions(self) -> tuple[str, str]:
        answer = self.check()
        return answer["current"], answer["upstream"]

    def deploy(self, commit: str) -> str:
        # Deploy with the script of the version being installed.
        try:
            git(self.repo, "fetch", "--quiet", "--no-tags", "origin", self.ref)
            text = git(self.repo, "show", f"{commit}:{SCRIPT}") + "\n"
        except ValueError as exc:
            raise UpdateError(str(exc)) from exc
        script = self.home / "update_server.next.sh"
        script.write_text(text, encoding="utf-8")
        if subprocess.run(["bash", "-n", str(script)], check=False).returncode:
            raise RolledBack("its update script is broken, so nothing was changed")
        code, answer, log = self._script(script, "apply", commit)
        if code == ROLLED_BACK:
            raise RolledBack(_reason(log, code))
        if code:
            reason = _reason(log, code)
            if "local changes" in reason or "its own commits" in reason:
                raise Blocked(reason)
            raise UpdateError(reason)
        self.settled(commit)
        return "current" if answer.get("status") == "current" else "updated"

    def settled(self, commit: str) -> None:
        """Move the updater to a version that is live, if it still works."""
        try:
            before = git(self.repo, "rev-parse", "HEAD")
            if before == commit:
                return
            git(self.repo, "fetch", "--quiet", "--no-tags", "origin", self.ref)
            git(self.repo, "checkout", "--quiet", "--detach", commit)
        except ValueError:
            return
        if verify(self.repo, updater=True):
            git(self.repo, "checkout", "--quiet", "--detach", before)

    def notify(self, result: dict) -> None:
        """Leave the news where the server reads it and tells the owner."""
        if not self.data:
            raise UpdateError("the server's data folder is not known")
        _publish(Path(self.data) / "update-notice.json", json.dumps({
            "result": result["status"], "commit": result.get("commit", ""),
            "text": f"Matrix server: {describe(result)}", "at": result.get("at", 0),
        }))
