"""Check and apply updates using the project's Git checkout or Python install."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from .terminal_ui import Style
from .terminal_views import update as update_view

REPOSITORY = "https://github.com/maivand-rahmani/matrix.git"


def register(sub):
    update = sub.add_parser("update", help="check for updates or apply a fast-forward update")
    update.add_argument("--apply", action="store_true", help="install the available update")
    update.add_argument("--repo", type=Path, help="path to the Matrix Git checkout")
    update.add_argument("--pip", action="store_true", help="target the current Python installation")
    update.add_argument("--json", action="store_true", help="emit a JSON object")
    update.set_defaults(terminal_handler=run)


def _command(*command, cwd=None) -> str:
    result = subprocess.run(
        command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=300, check=False,
    )
    if result.returncode:
        # Git and pip may print an authenticated remote URL on error.
        raise ValueError(f"{command[0]} failed with exit code {result.returncode}")
    return result.stdout.strip()


def _git(repo, *args):
    return _command("git", *args, cwd=repo)


def _remote_commit(repo, remote, ref):
    listing = _git(repo, "ls-remote", "--exit-code", remote, ref)
    commit = listing.split()[0]
    if len(commit) != 40 or any(char not in "0123456789abcdef" for char in commit):
        raise ValueError("could not identify the upstream commit")
    return commit


def _checkout(args, repo):
    if not (repo / ".git").exists() or not (repo / "src/matrix_alice/cli.py").is_file():
        raise ValueError("pass --repo with the Matrix checkout, or choose --pip")
    branch = _git(repo, "branch", "--show-current")
    if not branch:
        raise ValueError("the checkout must be on a branch with a configured upstream")
    remote = _git(repo, "config", "--get", f"branch.{branch}.remote")
    ref = _git(repo, "config", "--get", f"branch.{branch}.merge")
    before = _git(repo, "rev-parse", "HEAD")
    upstream = _remote_commit(repo, remote, ref)
    result = {"mode": "checkout", "current": before, "upstream": upstream, "status": "current"}
    if before != upstream:
        result["status"] = "different"
        if args.apply:
            if _git(repo, "status", "--porcelain"):
                raise ValueError("commit or stash local changes before updating")
            _git(repo, "fetch", "--no-tags", "--", remote, ref)
            if _git(repo, "rev-parse", "FETCH_HEAD") != upstream:
                raise ValueError("the upstream changed during the update; check again")
            _git(repo, "merge", "--ff-only", upstream)
            current = _git(repo, "rev-parse", "HEAD")
            result.update(current=current, status="updated" if current == upstream else "local_ahead")
    return result


def _pip(args):
    from importlib.metadata import distribution

    direct_url = distribution("matrix-alice").read_text("direct_url.json")
    current = json.loads(direct_url or "{}").get("vcs_info", {}).get("commit_id")
    upstream = _remote_commit(None, REPOSITORY, "refs/heads/main")
    status = "current" if current == upstream else "available"
    if args.apply and current != upstream:
        _command(sys.executable, "-m", "pip", "install", "--no-input", "--upgrade", "--force-reinstall",
                 f"matrix-alice @ git+{REPOSITORY}@{upstream}")
        current, status = upstream, "updated"
    return {"mode": "pip", "current": current, "upstream": upstream, "status": status}


def run(args) -> int:
    if args.pip and args.repo is not None:
        raise ValueError("choose either --repo or --pip")
    try:
        result = _pip(args) if args.pip else _checkout(
            args, args.repo or Path(__file__).resolve().parents[2],
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("the update check or install timed out") from exc
    if args.json:
        print(json.dumps(result))
    else:
        print("\n".join(update_view(result, Style())))
    return 0
