"""Keep the node running in the background as a user service.

Linux uses a systemd user unit; macOS uses a launchd agent in the user's
LaunchAgents folder. The same files that ``install.sh --node`` writes are
managed here so `matrix node run --background` works from the CLI alone.
"""

from __future__ import annotations

import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys

UNIT_NAME = "matrix-node.service"
LABEL = "matrix.node"


def _package_root() -> Path:
    import matrix_alice

    return Path(matrix_alice.__file__).resolve().parent.parent


def _escape_unit(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")


def linux_unit() -> Path:
    return Path.home() / ".config/systemd/user" / UNIT_NAME


def macos_plist() -> Path:
    return Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"


def systemd_unit_text(folder: Path, python: str | None = None) -> str:
    python = python or sys.executable
    return (
        "[Unit]\n"
        "Description=Matrix node\n"
        "After=network-online.target\n"
        "\n"
        "[Service]\n"
        f'Environment="PYTHONPATH={_escape_unit(str(_package_root()))}"\n'
        f'Environment="PATH={_escape_unit(os.environ.get("PATH", ""))}"\n'
        f'Environment="MATRIX_NODE_DIR={_escape_unit(str(folder))}"\n'
        'Environment="PYTHONUNBUFFERED=1"\n'
        f'ExecStart="{_escape_unit(python)}" -m matrix_alice node run\n'
        "Restart=always\n"
        "RestartSec=5\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def launchd_plist_bytes(folder: Path, python: str | None = None) -> bytes:
    python = python or sys.executable
    log = str(folder / "node.log")
    payload = {
        "Label": LABEL,
        "ProgramArguments": [python, "-m", "matrix_alice", "node", "run"],
        "EnvironmentVariables": {
            "PYTHONPATH": str(_package_root()),
            "PATH": os.environ.get("PATH", ""),
            "MATRIX_NODE_DIR": str(folder),
            "PYTHONUNBUFFERED": "1",
        },
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML)


def _run(command: list[str], *, required: bool = True) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, check=False, timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        if required:
            raise ValueError(f"`{command[0]}` failed: {exc}") from exc
        return subprocess.CompletedProcess(command, 1, "", str(exc))
    if required and result.returncode:
        message = (result.stderr or result.stdout or "").strip().splitlines()
        detail = message[-1] if message else f"exit code {result.returncode}"
        raise ValueError(f"`{' '.join(command[:2])}` failed: {detail}")
    return result


def _start_linux(folder: Path) -> list[str]:
    if not shutil.which("systemctl"):
        raise ValueError("install systemd or keep `matrix node run` open in a terminal")
    if _run(["systemctl", "--user", "show-environment"], required=False).returncode:
        raise ValueError(
            "no user systemd here; keep `matrix node run` open, "
            "or start it with nohup from your shell"
        )
    unit = linux_unit()
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text(systemd_unit_text(folder), encoding="utf-8")
    _run(["systemctl", "--user", "daemon-reload"])
    _run(["systemctl", "--user", "enable", UNIT_NAME])
    _run(["systemctl", "--user", "restart", UNIT_NAME])
    return [
        "The node runs in the background.",
        f"  log: journalctl --user -u {UNIT_NAME} -f",
        "  stop: matrix node run --stop",
    ]


def _start_macos(folder: Path) -> list[str]:
    plist = macos_plist()
    plist.parent.mkdir(parents=True, exist_ok=True)
    folder.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(launchd_plist_bytes(folder))
    target = f"gui/{os.getuid()}/{LABEL}"
    _run(["launchctl", "bootout", target], required=False)
    _run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(plist)])
    return [
        "The node runs in the background.",
        f"  log: tail -n 50 -f {folder / 'node.log'}",
        "  stop: matrix node run --stop",
    ]


def start(folder: Path) -> list[str]:
    """Install (or update) and start the user service that runs this node."""
    folder = Path(folder)
    if sys.platform == "darwin":
        return _start_macos(folder)
    if sys.platform.startswith("linux"):
        return _start_linux(folder)
    raise ValueError(
        "background node service needs systemd (Linux) or launchd (macOS); "
        "keep `matrix node run` open instead"
    )


def _stop_linux() -> list[str]:
    unit = linux_unit()
    if not unit.exists():
        return ["No background node service is installed."]
    result = _run(["systemctl", "--user", "stop", UNIT_NAME], required=False)
    if result.returncode:
        return ["The background node service is not running."]
    return ["The background node service was stopped."]


def _stop_macos() -> list[str]:
    if not macos_plist().exists():
        return ["No background node service is installed."]
    target = f"gui/{os.getuid()}/{LABEL}"
    result = _run(["launchctl", "bootout", target], required=False)
    if result.returncode:
        return ["The background node service is not running."]
    return ["The background node service was stopped."]


def stop() -> list[str]:
    """Stop the background node service, if it is running."""
    if sys.platform == "darwin":
        return _stop_macos()
    if sys.platform.startswith("linux"):
        return _stop_linux()
    return ["No background node service is supported on this system."]
