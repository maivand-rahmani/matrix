"""Update the checkout this computer runs from, and the node that uses it."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

from ...integrations.system.git import git
from .auto import Blocked, RolledBack, UpdateError, describe

REPOSITORY = "https://github.com/maivand-rahmani/matrix.git"
UNIT = "matrix-node.service"
LABEL = "matrix.node"


def _run(command: list[str], *, env=None, cwd=None, timeout=180) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(command, 1, "", type(exc).__name__)


def verify(repo: Path, *, updater: bool = False) -> str:
    """Why the code in ``repo`` cannot start, or ``""`` when it can.

    The new code checks itself with ``update auto selftest``, so that command
    must stay: older installations call it before they accept an update.
    """
    source = Path(repo) / "src"
    env = {**os.environ, "PYTHONPATH": str(source)}
    checks = [
        ("does not compile", [sys.executable, "-m", "compileall", "-q", str(source)]),
        ("does not start", [sys.executable, "-m", "matrix_alice", "--version"]),
    ]
    if updater:
        checks.append((
            "cannot update itself",
            [sys.executable, "-m", "matrix_alice", "update", "auto", "selftest"],
        ))
    for problem, command in checks:
        if _run(command, env=env, cwd=source).returncode:
            return f"the new code {problem}"
    return ""


# ── the background node ─────────────────────────────────────────────────────

def _escaped(path: str, kind: str) -> str:
    """A path the way install.sh writes it into a unit file or a plist."""
    if kind == "unit":
        return path.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return path.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _uses(file: Path, repo: Path, kind: str) -> bool:
    try:
        return _escaped(str(repo / "src"), kind) in file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False


def node_service(repo: Path) -> dict | None:
    """The background service that runs the node from ``repo``."""
    if _uses(Path.home() / ".config/systemd/user" / UNIT, repo, "unit"):
        return {
            "restart": ["systemctl", "--user", "restart", UNIT],
            "by_hand": "systemctl --user restart matrix-node",
            "status": ["systemctl", "--user", "show", UNIT, "-p", "ActiveState", "-p", "MainPID"],
        }
    if _uses(Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist", repo, "plist"):
        target = f"gui/{os.getuid()}/{LABEL}"
        return {
            "restart": ["launchctl", "kickstart", "-k", target],
            "by_hand": f"launchctl kickstart -k gui/$(id -u)/{LABEL}",
            "status": ["launchctl", "print", target],
        }
    return None


def running_pid(service: dict) -> int:
    """The node's process id, or 0 when it is not running."""
    result = _run(service["status"], timeout=30)
    if result.returncode:
        return 0
    text = result.stdout
    if "ActiveState=" in text and "ActiveState=active" not in text:
        return 0
    found = re.search(r"^\s*(?:MainPID|pid)\s*=\s*(\d+)", text, re.MULTILINE)
    return int(found.group(1)) if found else 0


def restart_and_watch(service: dict, *, sleep=time.sleep, seconds: float = 20) -> bool:
    """Restart the node; true when the same process is still there afterwards."""
    if _run(service["restart"], timeout=60).returncode:
        return False
    sleep(3)
    first = running_pid(service)
    sleep(seconds)
    return first > 0 and running_pid(service) == first


# ── the checkout ────────────────────────────────────────────────────────────

class CheckoutTarget:
    def __init__(self, repo: Path, *, sleep=time.sleep):
        self.repo = Path(repo)
        self.sleep = sleep
        self.repository = REPOSITORY

    def _upstream(self) -> tuple[str, str]:
        try:
            branch = git(self.repo, "branch", "--show-current")
            remote = git(self.repo, "config", "--get", f"branch.{branch}.remote")
            ref = git(self.repo, "config", "--get", f"branch.{branch}.merge")
        except ValueError:
            return REPOSITORY, "refs/heads/main"
        return remote, ref

    def versions(self) -> tuple[str, str]:
        remote, ref = self._upstream()
        try:
            installed = git(self.repo, "rev-parse", "HEAD")
        except ValueError as exc:
            raise Blocked(f"{self.repo} is not a Git checkout") from exc
        try:
            self.repository = git(self.repo, "remote", "get-url", remote)
        except ValueError:
            self.repository = remote
        try:
            git(self.repo, "fetch", "--quiet", "--no-tags", "--", remote, ref)
            latest = git(self.repo, "rev-parse", "FETCH_HEAD")
        except ValueError as exc:
            raise UpdateError(str(exc)) from exc
        try:
            # A checkout with commits of its own on top already has the latest.
            git(self.repo, "merge-base", "--is-ancestor", latest, installed)
        except ValueError:
            return installed, latest
        return latest, latest

    def _go_back(self, commit: str) -> None:
        git(self.repo, "reset", "--quiet", "--keep", commit)

    def deploy(self, commit: str) -> str:
        if git(self.repo, "status", "--porcelain", "--untracked-files=no"):
            raise Blocked(f"commit or stash your changes in {self.repo}")
        before = git(self.repo, "rev-parse", "HEAD")
        service = node_service(self.repo)
        # A node its owner stopped stays stopped.
        running = bool(service and running_pid(service))
        try:
            git(self.repo, "merge", "--quiet", "--ff-only", commit)
        except ValueError as exc:
            raise Blocked(f"{self.repo} has its own commits; update it with Git") from exc
        problem = verify(self.repo, updater=True)
        if problem:
            self._go_back(before)
            raise RolledBack(problem)
        if running and not restart_and_watch(service, sleep=self.sleep):
            self._go_back(before)
            restart_and_watch(service, sleep=self.sleep)
            raise RolledBack("the node stopped right after starting")
        return "updated"

    def settled(self, commit: str) -> None:
        """Nothing to do: the checkout is the updater."""

    def notify(self, result: dict) -> None:
        """Tell the owner about trouble, through the main Matrix."""
        if result["status"] == "updated":
            return
        name = os.uname().nodename
        _run([
            sys.executable, "-m", "matrix_alice", "publish", f"update.{result['status']}",
            "--subject", f"Matrix on {name}: {describe(result)}",
            "--key", f"{name}:{result['status']}:{result.get('commit', '')}",
        ], env={**os.environ, "PYTHONPATH": str(self.repo / "src")}, timeout=60)
