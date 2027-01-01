"""`matrix update`: find how Matrix runs here, or on the main server, and update that."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import installation
from .terminal_ui import Style
from .terminal_views import update as update_view

REPOSITORY = "https://github.com/maivand-rahmani/matrix.git"
SERVER_SCRIPT = Path(__file__).with_name("templates") / "update_server.sh"
LOCAL_TARGETS = ("here", "self", "local")
MAIN_TARGETS = ("main", "server", "remote")


def register(sub):
    update = sub.add_parser(
        "update",
        help="update Matrix on this computer, or on the main server with `update main`",
        description="Update Matrix. With no arguments it updates this computer: it finds its\n"
        "own folder, gets the new code and restarts what runs it.\n"
        "`update main` does the same on the main server, over SSH.",
    )
    update.add_argument(
        "target", nargs="?", default="here", type=str.lower,
        choices=(*LOCAL_TARGETS, *MAIN_TARGETS), metavar="here|main",
        help="here (default) or main; self and local mean here, server and remote mean main",
    )
    update.add_argument("--check", action="store_true", help="only say whether an update exists")
    update.add_argument("--apply", action="store_true", help="install it (already the default)")
    update.add_argument("--force", action="store_true", help="redeploy even when nothing changed")
    update.add_argument("--skip-tests", action="store_true", help="do not test before deploying")
    update.add_argument("--repo", type=Path, help="update this Git checkout")
    update.add_argument("--pip", action="store_true", help="update the current Python installation")
    update.add_argument("--json", action="store_true", help="emit a JSON object")
    update.set_defaults(terminal_handler=run)


def _command(*command, cwd=None) -> str:
    result = subprocess.run(
        command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=300, check=False,
    )
    if result.returncode:
        # Git and pip may print an authenticated remote URL on error.
        name = "pip" if "pip" in command else f"{command[0]} {command[1]}"
        raise ValueError(
            f"`{name}` failed with exit code {result.returncode}; "
            "check the network and try again"
        )
    return result.stdout.strip()


def _git(repo, *args):
    if repo is not None and not shutil.which("git"):
        raise ValueError("install Git to update this checkout")
    return _command("git", *args, cwd=repo)


def _remote_commit(repo, remote, ref):
    listing = _git(repo, "ls-remote", "--exit-code", remote, ref)
    commit = listing.split()[0] if listing else ""
    if len(commit) != 40 or any(char not in "0123456789abcdef" for char in commit):
        raise ValueError("could not identify the upstream commit")
    return commit


def _upstream(repo):
    """The branch's upstream, or the main repository for a checkout without one."""
    try:
        branch = _git(repo, "branch", "--show-current")
        if branch:
            return (_git(repo, "config", "--get", f"branch.{branch}.remote"),
                    _git(repo, "config", "--get", f"branch.{branch}.merge"))
    except ValueError:
        pass
    return REPOSITORY, "refs/heads/main"


def _checkout(args, repo):
    if not installation.is_checkout(repo):
        raise ValueError(f"{repo} is not a Matrix Git checkout")
    remote, ref = _upstream(repo)
    before = _git(repo, "rev-parse", "HEAD")
    upstream = _remote_commit(repo, remote, ref)
    result = {"mode": "checkout", "current": before, "upstream": upstream, "status": "current"}
    if before != upstream:
        result["status"] = "different"
        if args.apply:
            # Untracked files stay: Git itself refuses to overwrite one.
            if _git(repo, "status", "--porcelain", "--untracked-files=no"):
                raise ValueError(f"commit or stash your changes in {repo} before updating")
            _git(repo, "fetch", "--no-tags", "--", remote, ref)
            upstream = _git(repo, "rev-parse", "FETCH_HEAD")
            try:
                _git(repo, "merge", "--ff-only", upstream)
            except ValueError as exc:
                raise ValueError(
                    f"{repo} has its own commits, so it cannot be fast-forwarded; "
                    "update it with Git by hand"
                ) from exc
            current = _git(repo, "rev-parse", "HEAD")
            status = "local_ahead" if current != upstream else "updated"
            result.update(current=current, upstream=upstream,
                          status="current" if current == before else status)
    return result


def _pip(args):
    from importlib.metadata import PackageNotFoundError, distribution

    try:
        direct_url = distribution("matrix-alice").read_text("direct_url.json")
    except PackageNotFoundError as exc:
        raise ValueError("Matrix is not installed with pip here; drop --pip") from exc
    current = json.loads(direct_url or "{}").get("vcs_info", {}).get("commit_id")
    upstream = _remote_commit(None, REPOSITORY, "refs/heads/main")
    status = "current" if current == upstream else "available"
    if args.apply and (current != upstream or getattr(args, "force", False)):
        _command(sys.executable, "-m", "pip", "install", "--no-input", "--upgrade", "--force-reinstall",
                 f"matrix-alice @ git+{REPOSITORY}@{upstream}")
        current, status = upstream, "updated"
    return {"mode": "pip", "current": current, "upstream": upstream, "status": status}


# ── what runs the code ──────────────────────────────────────────────────────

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


def _restart_node(repo: Path) -> list[str]:
    """Restart the background node that runs this checkout; say what happened."""
    unit = Path.home() / ".config/systemd/user/matrix-node.service"
    plist = Path.home() / "Library/LaunchAgents/matrix.node.plist"
    if _uses(unit, repo, "unit"):
        command = ["systemctl", "--user", "restart", "matrix-node.service"]
        by_hand = "systemctl --user restart matrix-node"
    elif _uses(plist, repo, "plist"):
        command = ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/matrix.node"]
        by_hand = "launchctl kickstart -k gui/$(id -u)/matrix.node"
    else:
        return []
    try:
        _command(*command)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return [f"Restart the node yourself: {by_hand}"]
    return ["The background node was restarted."]


def _after_update(repo: Path) -> list[str]:
    done = _restart_node(repo)
    if done:
        return done
    from .node.agent import Agent

    if Agent().load().get("server"):
        return [
            "Restart the running node to use this code: "
            "press Ctrl+C in `matrix node run` and start it again."
        ]
    return ["Restart a running `matrix serve` to use the new code."]


# ── a server on this computer or the main one ───────────────────────────────

def _script_env(args) -> dict:
    env = {name: os.environ[name] for name in ("MATRIX_REPO", "MATRIX_REF", "MATRIX_DIR")
           if os.environ.get(name)}
    if args.json:
        env["MATRIX_JSON"] = "1"
    if args.force:
        env["MATRIX_FORCE"] = "1"
    if args.skip_tests:
        env["SKIP_TESTS"] = "1"
    return env


def _server_here(args, folder: Path | None = None) -> int:
    env = _script_env(args)
    if folder is not None:
        env["MATRIX_DIR"] = str(folder)
    if not shutil.which("bash"):
        raise ValueError("updating a server needs bash")
    return subprocess.run(
        ["bash", str(SERVER_SCRIPT), "apply" if args.apply else "check"],
        env={**os.environ, **env}, check=False,
    ).returncode


def _main_destination() -> str | None:
    """The SSH destination of the main server; ask once when it is not known."""
    from .node.agent import Agent

    agent = Agent()
    destination = agent.main_ssh()
    if destination or not sys.stdin.isatty():
        return destination
    print("How do you reach the main Matrix over SSH? (as in `ssh user@host`)", file=sys.stderr)
    destination = input("SSH destination: ").strip()
    if destination:
        agent.set_main_ssh(destination)
    return destination or None


def _main(args) -> int:
    from .node.agent import Agent
    from .node.control import run_script

    agent = Agent()
    paired = bool(agent.load().get("server"))
    destination = agent.main_ssh()
    if not paired and not destination:
        if installation.server_here() or installation.compose_checkout():
            return _local(args)  # this computer is the main one
    destination = destination or _main_destination()
    if not destination:
        raise ValueError("say where the main Matrix is first: matrix node main USER@HOST")
    if not args.json:
        print(f"Updating the main Matrix on {destination}…" if args.apply
              else f"Checking the main Matrix on {destination}…", flush=True)
    return run_script(
        destination, SERVER_SCRIPT.read_text(encoding="utf-8"),
        ["apply" if args.apply else "check"], _script_env(args),
    )


# ── this computer ───────────────────────────────────────────────────────────

def _show(result: dict, args, notes: list[str]) -> int:
    if args.json:
        print(json.dumps(result))
        return 0
    ui = Style()
    print("\n".join(update_view(result, ui)))
    for note in notes:
        print(ui.dim(f"  {note}"))
    return 0


def _local(args) -> int:
    if args.pip:
        result = _pip(args)
        notes = ["Restart Matrix to use it."] if result["status"] == "updated" else []
        return _show(result, args, notes)
    repo = args.repo or (installation.ROOT if installation.is_checkout() else None)
    if repo is None:
        if installation.server_here():
            return _server_here(args)
        from importlib.metadata import PackageNotFoundError, distribution

        try:
            distribution("matrix-alice")
        except PackageNotFoundError as exc:
            raise ValueError(
                "could not tell how Matrix is installed here; pass --repo FOLDER"
            ) from exc
        return _local(_with(args, pip=True))
    repo = repo.expanduser().resolve()
    # A server needs more than new files: a container rebuild or a service restart.
    if installation.compose_checkout(repo) or installation.uses_system_unit(repo):
        return _server_here(args, repo)
    result = _checkout(args, repo)
    # A running node may still hold code from before the checkout was updated.
    # Restart it (or tell the user how) even when the checkout is already current.
    active = args.apply and result["status"] in ("current", "updated", "local_ahead")
    notes = _after_update(repo) if active else []
    return _show(result, args, notes)


def _with(args, **changes):
    from argparse import Namespace

    return Namespace(**{**vars(args), **changes})


def run(args) -> int:
    if args.pip and args.repo is not None:
        raise ValueError("choose either --repo or --pip")
    main = args.target in MAIN_TARGETS
    if main and (args.pip or args.repo is not None):
        raise ValueError("--repo and --pip describe this computer; drop them for `update main`")
    args = _with(args, apply=not args.check)
    try:
        return _main(args) if main else _local(args)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("the update took too long and was stopped; run it again") from exc
