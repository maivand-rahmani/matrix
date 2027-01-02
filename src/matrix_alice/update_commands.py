"""`matrix update`: find how Matrix runs here, or on the main server, and update that."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import installation
from .terminal_ui import Style
from .terminal_views import update as update_view

REPOSITORY = "https://github.com/maivand-rahmani/matrix.git"
SERVER_SCRIPT = Path(__file__).with_name("templates") / "update_server.sh"
AUTO_SCRIPT = SERVER_SCRIPT.with_name("auto_update.sh")
LOCAL_TARGETS = ("here", "self", "local")
MAIN_TARGETS = ("main", "server", "remote")
AUTO_ACTIONS = {
    "on": "on", "enable": "on", "off": "off", "disable": "off",
    "status": "status", "run": "run", "now": "run", "selftest": "selftest",
}
AUTO_MINUTES = 15


def parse(words) -> tuple[str, str | None]:
    """The place to update and, for automatic updates, what to do with them."""
    rest = list(words)
    target = rest.pop(0) if rest and rest[0] in (*LOCAL_TARGETS, *MAIN_TARGETS) else "here"
    if not rest:
        return target, None
    if rest[0] != "auto" or len(rest) > 2 or (len(rest) == 2 and rest[1] not in AUTO_ACTIONS):
        raise ValueError(
            "say `matrix update`, `matrix update main` or "
            "`matrix update [main] auto on|off|status|run`"
        )
    return target, AUTO_ACTIONS[rest[1]] if len(rest) == 2 else "status"


def register(sub):
    update = sub.add_parser(
        "update",
        help="update Matrix on this computer, or on the main server with `update main`",
        description="Update Matrix. With no arguments it updates this computer: it finds its\n"
        "own folder, gets the new code and restarts what runs it.\n"
        "`update main` does the same on the main server, over SSH.\n\n"
        "`update auto on` does it by itself from then on: every 15 minutes it\n"
        "looks for a new version that passed its tests, installs it and goes back\n"
        "to the previous one if it does not work. `update main auto on` sets the\n"
        "same up on the server. Also: auto off, auto status, auto run.",
    )
    update.add_argument(
        "words", nargs="*", type=str.lower, metavar="WHAT",
        help="nothing or `here` for this computer, `main` for the server; "
        "add `auto on|off|status|run` for automatic updates",
    )
    update.add_argument("--server", action="store_true", help=argparse.SUPPRESS)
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
            if current != before:
                result["previous"] = before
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

def _restart_node(repo: Path) -> list[str]:
    """Restart the background node that runs this checkout; say what happened."""
    from .services.updates.node import node_service

    service = node_service(repo)
    if service is None:
        return []
    try:
        _command(*service["restart"])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return [f"Restart the node yourself: {service['by_hand']}"]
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
        raise ValueError("updating a server needs bash; install it and run again")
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


def _main_server(args) -> str | None:
    """Where the main Matrix is over SSH, or ``None`` when it is this computer."""
    from .node.agent import Agent

    agent = Agent()
    paired = bool(agent.load().get("server"))
    destination = agent.main_ssh()
    if not paired and not destination:
        if installation.server_here() or installation.compose_checkout():
            return None
    destination = destination or _main_destination()
    if not destination:
        raise ValueError("say where the main Matrix is first: matrix node main USER@HOST")
    return destination


def _main(args) -> int:
    from .node.control import run_script

    destination = _main_server(args)
    if destination is None:
        return _local(args)  # this computer is the main one
    if not args.json:
        print(f"Updating the main Matrix on {destination}…" if args.apply
              else f"Checking the main Matrix on {destination}…", flush=True)
    return run_script(
        destination, SERVER_SCRIPT.read_text(encoding="utf-8"),
        ["apply" if args.apply else "check"], _script_env(args),
    )


# ── automatic updates ───────────────────────────────────────────────────────

def _auto(args, action: str) -> int:
    if action == "selftest":
        return _selftest()
    if args.server:
        return _auto_server(args, action)
    if args.target in MAIN_TARGETS:
        destination = _main_server(args)
        if destination is not None:
            from .node.control import run_script

            return run_script(
                destination, AUTO_SCRIPT.read_text(encoding="utf-8"), [action], _script_env(args),
            )
    elif not (installation.server_here() or installation.compose_checkout()):
        return _auto_node(args, action)
    # This computer is the server.
    if not shutil.which("bash"):
        raise ValueError("updating a server needs bash; install it and run again")
    return subprocess.run(
        ["bash", str(AUTO_SCRIPT), action], env={**os.environ, **_script_env(args)}, check=False,
    ).returncode


def _selftest() -> int:
    """Older installations run this before they accept a version with this code."""
    from .core.updates import next_step
    from .integrations.system import schedule  # noqa: F401
    from .node import agent, control, service  # noqa: F401
    from .services.updates import auto, node, server  # noqa: F401

    if next_step("a", "b", {}) != "update":
        return 1
    print("ok")
    return 0


def _auto_home() -> Path:
    named = os.environ.get("MATRIX_AUTO_HOME")
    return Path(named) if named else Path.home() / ".local/share/matrix-auto-update"


def _schedule_env(source: Path) -> dict:
    """What a scheduled run needs: it starts with almost no environment."""
    env = {
        "PYTHONPATH": str(source),
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(Path.home()),
        "PYTHONUNBUFFERED": "1",
    }
    for name in ("MATRIX_AUTO_HOME", "MATRIX_NODE_DIR", "MATRIX_REPO", "MATRIX_REF",
                 "MATRIX_DIR", "MATRIX_HEALTH_URL"):
        if os.environ.get(name):
            env[name] = os.environ[name]
    return env


def _root_without_password() -> bool:
    if getattr(os, "geteuid", lambda: 0)() == 0:
        return True
    try:
        return subprocess.run(
            ["sudo", "-n", "true"], capture_output=True, check=False, timeout=30,
        ).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _auto_server(args, action: str) -> int:
    from .config import load_settings
    from .services.updates.auto import UpdateError
    from .services.updates.server import ServerTarget

    home = _auto_home()
    settings = load_settings()
    target = ServerTarget(home, repository=settings.update_repository, ref=settings.update_ref)
    command = [sys.executable, "-m", "matrix_alice", "update", "auto", "run", "--server"]
    if action == "on":
        try:
            found = target.check()  # fails now when there is no server to update
        except UpdateError as exc:
            raise ValueError(str(exc)) from exc
        needs_root = found.get("mode") in ("staged", "copied") or installation.uses_system_unit(
            Path(found.get("dir") or "/nonexistent"))
        if needs_root and not _root_without_password():
            raise ValueError(
                "updating this server needs root; log in as root and run: matrix update auto on")
    env = _schedule_env(target.repo / "src")
    env["MATRIX_AUTO_HOME"] = str(home)
    return _auto_action(args, action, target, home, command, env, where="main ", unattended=True)


def _auto_node(args, action: str) -> int:
    from .services.updates.node import CheckoutTarget

    checkout = installation.is_checkout()
    if action in ("on", "run"):
        if sys.platform != "darwin" and not sys.platform.startswith("linux"):
            raise ValueError("automatic updates need Linux or macOS; run `matrix update` by hand")
        if not checkout:
            raise ValueError(
                "automatic updates need a Git checkout; install with: ./install.sh --node")
    command = [sys.executable, "-m", "matrix_alice", "update", "auto", "run"]
    return _auto_action(
        args, action, CheckoutTarget(installation.ROOT), _auto_home(), command,
        _schedule_env(installation.ROOT / "src"), where="", unattended=False,
    )


def _auto_action(args, action, target, home, command, env, *, where, unattended) -> int:
    from .integrations.system import schedule
    from .services.updates.auto import State, describe, run_once

    if action == "run":
        result = run_once(target, home)
        stamp = time.strftime("%Y-%m-%d %H:%M")
        print(json.dumps(result) if args.json else f"{stamp}  {describe(result)}")
        return 1 if result["status"] in ("failed", "rolled_back", "gave_up", "blocked") else 0
    if action == "on":
        schedule.install(command, env, home / "auto-update.log",
                         minutes=AUTO_MINUTES, unattended=unattended)
    elif action == "off":
        schedule.remove()
    runner = schedule.installed()
    last = State(home).load().get("last")
    if args.json:
        print(json.dumps({"enabled": bool(runner), "scheduler": runner, "last": last}))
        return 0
    ui = Style()
    if runner:
        print(f"Automatic updates are on: every {AUTO_MINUTES} minutes ({runner}).")
        if action == "on":
            print(ui.dim("  Only versions that passed their tests on GitHub are installed."))
            print(ui.dim("  The first check is within a few minutes."))
    else:
        print("Automatic updates are off.")
    if last and action != "off":
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(last.get("at", 0)))
        print(f"  Last check {when}: {describe(last)}")
    turn = "off" if runner else "on"
    print(ui.dim(f"  Turn them {turn}: matrix update {where}auto {turn}"))
    return 0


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
    if result.get("previous"):
        from .services.updates.node import verify

        problem = verify(repo)
        if problem:
            _git(repo, "reset", "--quiet", "--keep", result["previous"])
            raise ValueError(
                f"{problem}, so the previous version was kept; "
                "run `matrix update` again after the next fix"
            )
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
    target, auto = parse(args.words)
    args = _with(args, target=target)
    main = target in MAIN_TARGETS
    if main and (args.pip or args.repo is not None):
        raise ValueError("--repo and --pip describe this computer; drop them for `update main`")
    args = _with(args, apply=not args.check)
    try:
        if auto:
            return _auto(args, auto)
        return _main(args) if main else _local(args)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("the update took too long and was stopped; run it again") from exc
