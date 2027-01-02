"""One automatic update: wait for the tests, deploy, and remember what failed."""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

from ...core.updates import MAX_FAILURES, github_slug, next_step, tests_state

#: Results the owner is told about once.
NEWS = ("updated", "rolled_back", "gave_up", "blocked")


class UpdateError(Exception):
    """The update could not be done; another try may work."""


class Blocked(UpdateError):
    """This installation needs its owner first, for example local changes."""


class RolledBack(UpdateError):
    """The new version did not work and the previous one is back."""


def commit_tests(repository: str, commit: str, *, client=None) -> str:
    """The state of GitHub's tests for a commit; ``unknown`` when unreadable."""
    slug = github_slug(repository)
    if slug is None:
        return "passed"  # not on GitHub: only the health checks can judge it
    if client is None:
        from ...integrations.github.client import GitHubClient

        client = GitHubClient()
    try:
        payload, _ = client.get(f"/repos/{slug}/commits/{commit}/check-runs?per_page=100")
        return tests_state((payload or {}).get("check_runs"))
    except Exception:  # network, rate limit or an unexpected answer: ask again later
        return "unknown"


class State:
    """What the updater remembers between runs."""

    def __init__(self, home: Path):
        self.home = Path(home)
        self.path = self.home / "auto-update.json"

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def save(self, data: dict) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        draft = self.path.with_suffix(".new")
        draft.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(draft, self.path)

    @contextmanager
    def lock(self):
        """``True`` for the one run that may update; ``False`` for the others."""
        import fcntl

        self.home.mkdir(parents=True, exist_ok=True)
        with open(self.home / "auto-update.lock", "w", encoding="utf-8") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                yield False
                return
            yield True


def _decide(target, state: dict, checks) -> dict:
    try:
        installed, latest = target.versions()
    except Blocked as exc:
        return {"status": "blocked", "detail": str(exc)}
    except UpdateError as exc:
        return {"status": "offline", "detail": str(exc)}
    result = {"installed": installed, "commit": latest, "detail": ""}
    failures = state.setdefault("failures", {})
    step = next_step(installed, latest, failures)
    if step == "current":
        target.settled(latest)
        return {**result, "status": "current"}
    if step == "given_up":
        return {**result, "status": "gave_up",
                "detail": "it did not work before; waiting for a newer version"}
    tests = checks(target.repository, latest)
    if tests != "passed":
        words = {
            "running": "its tests are still running",
            "failed": "its tests failed",
            "missing": "its tests have not started",
        }.get(tests, "its test results cannot be read")
        return {**result, "status": "waiting", "detail": words}
    try:
        status = target.deploy(latest)
    except RolledBack as exc:
        failures[latest] = MAX_FAILURES
        return {**result, "status": "rolled_back", "detail": str(exc)}
    except Blocked as exc:
        return {**result, "status": "blocked", "detail": str(exc)}
    except UpdateError as exc:
        failures[latest] = int(failures.get(latest, 0)) + 1
        status = "gave_up" if failures[latest] >= MAX_FAILURES else "failed"
        return {**result, "status": status, "detail": str(exc)}
    if status == "updated":
        result["installed"] = latest
    failures.pop(latest, None)
    return {**result, "status": status}


def run_once(target, home: Path, *, checks=commit_tests, clock=time.time) -> dict:
    """Update ``target`` if there is a tested new version; return what happened."""
    store = State(home)
    with store.lock() as ours:
        if not ours:
            return {"status": "busy", "detail": "another update is running"}
        state = store.load()
        previous = state.get("last") or {}
        result = _decide(target, state, checks)
        result["at"] = int(clock())
        state["last"] = result
        # Only the newest failures matter.
        state["failures"] = dict(list(state.get("failures", {}).items())[-5:])
        # The same trouble is found on every run; say it once.
        told = [result["status"], result.get("commit", "")]
        if result["status"] in NEWS and told != state.get("told"):
            try:
                target.notify(result)
                state["told"] = told
            except Exception:
                pass  # news must never stop an update; the next run tries again
        elif result["status"] == "current" and previous.get("status") != "current":
            state.pop("told", None)
        store.save(state)
        return result


def describe(result: dict) -> str:
    """One line for a log, a terminal or a message."""
    commit = str(result.get("commit") or "")[:12]
    detail = result.get("detail") or ""
    words = {
        "current": f"up to date ({commit})",
        "updated": f"updated to {commit}",
        "waiting": f"{commit} is not installed yet: {detail}",
        "rolled_back": f"{commit} did not work and was rolled back: {detail}",
        "failed": f"could not install {commit}, will try again: {detail}",
        "gave_up": f"stopped trying {commit}: {detail}",
        "blocked": f"needs you: {detail}",
        "offline": f"could not look for updates: {detail}",
        "busy": detail,
    }
    return words.get(result.get("status"), str(result.get("status")))
