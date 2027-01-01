"""What the automatic updater should do next. Pure decisions, no I/O."""

from __future__ import annotations

import re

#: Conclusions of a GitHub check that do not stop an update.
PASSING = ("success", "neutral", "skipped")
#: A commit that could not be deployed this many times is left alone.
MAX_FAILURES = 3

_GITHUB = re.compile(
    r"^(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
    r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$"
)


def github_slug(url: str) -> str | None:
    """``owner/name`` for a repository on GitHub, else ``None``."""
    match = _GITHUB.match(str(url or "").strip())
    return match.group(1) if match else None


def tests_state(check_runs) -> str:
    """``passed``, ``running``, ``failed`` or ``missing`` for one commit.

    Only GitHub Actions counts: other apps' checks (previews, bots) do not
    test this program.
    """
    runs = [
        run for run in check_runs or ()
        if (run.get("app") or {}).get("slug") == "github-actions"
    ]
    if not runs:
        return "missing"
    done = [run for run in runs if run.get("status") == "completed"]
    if any(run.get("conclusion") not in PASSING for run in done):
        return "failed"
    return "passed" if len(done) == len(runs) else "running"


def next_step(installed: str, latest: str, failures: dict) -> str:
    """``current``, ``given_up`` or ``update``."""
    if installed and installed == latest:
        return "current"
    if int(failures.get(latest, 0)) >= MAX_FAILURES:
        return "given_up"
    return "update"
