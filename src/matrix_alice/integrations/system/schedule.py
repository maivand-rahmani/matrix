"""Run one command every few minutes: systemd, launchd or cron."""

from __future__ import annotations

import getpass
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

UNIT = "matrix-update"
LABEL = "matrix.update"
CRON_MARK = "# matrix-auto-update"


def _run(command: list[str], *, text: str | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            command, input=text, capture_output=True, text=True, timeout=60, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(command, 1, "", str(exc))


def _checked(command: list[str], *, text: str | None = None) -> None:
    result = _run(command, text=text)
    if result.returncode:
        lines = (result.stderr or result.stdout or "").strip().splitlines()
        detail = lines[-1] if lines else f"exit code {result.returncode}"
        raise ValueError(f"`{' '.join(command[:2])}` failed: {detail}")


def _is_root() -> bool:
    return getattr(os, "geteuid", lambda: 1)() == 0


# ── systemd ─────────────────────────────────────────────────────────────────

def _systemd() -> tuple[Path, list[str]]:
    """Where the units go and how to reach that systemd."""
    if _is_root():
        return Path("/etc/systemd/system"), ["systemctl"]
    return Path.home() / ".config/systemd/user", ["systemctl", "--user"]


def _systemd_usable(unattended: bool) -> bool:
    if not sys.platform.startswith("linux") or not shutil.which("systemctl"):
        return False
    if _is_root():
        return Path("/run/systemd/system").is_dir()
    if _run(["systemctl", "--user", "show-environment"]).returncode:
        return False
    # A server must keep updating after its owner logs out.
    return not unattended or not _run(["loginctl", "enable-linger", getpass.getuser()]).returncode


def _unit_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")


def _install_systemd(command: list[str], env: dict, minutes: int) -> None:
    folder, systemctl = _systemd()
    folder.mkdir(parents=True, exist_ok=True)
    environment = "".join(
        f'Environment="{name}={_unit_value(str(value))}"\n' for name, value in env.items()
    )
    start = " ".join('"' + _unit_value(part).replace("$", "$$") + '"' for part in command)
    (folder / f"{UNIT}.service").write_text(
        "[Unit]\nDescription=Matrix automatic update\n\n"
        f"[Service]\nType=oneshot\n{environment}ExecStart={start}\n",
        encoding="utf-8",
    )
    (folder / f"{UNIT}.timer").write_text(
        "[Unit]\nDescription=Matrix automatic update\n\n"
        f"[Timer]\nOnActiveSec=1min\nOnUnitActiveSec={minutes}min\nRandomizedDelaySec=60\n\n"
        "[Install]\nWantedBy=timers.target\n",
        encoding="utf-8",
    )
    _checked([*systemctl, "daemon-reload"])
    _checked([*systemctl, "enable", f"{UNIT}.timer"])
    _checked([*systemctl, "restart", f"{UNIT}.timer"])


def _remove_systemd() -> bool:
    folder, systemctl = _systemd()
    timer = folder / f"{UNIT}.timer"
    if not timer.exists():
        return False
    _run([*systemctl, "disable", "--now", f"{UNIT}.timer"])
    timer.unlink()
    (folder / f"{UNIT}.service").unlink(missing_ok=True)
    _run([*systemctl, "daemon-reload"])
    return True


# ── launchd ─────────────────────────────────────────────────────────────────

def _plist() -> Path:
    return Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"


def _install_launchd(command: list[str], env: dict, minutes: int, log: Path) -> None:
    plist = _plist()
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": command,
        "EnvironmentVariables": {name: str(value) for name, value in env.items()},
        "RunAtLoad": True,
        "StartInterval": minutes * 60,
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
    }))
    _run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"])
    _checked(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(plist)])


def _remove_launchd() -> bool:
    plist = _plist()
    if not plist.exists():
        return False
    _run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"])
    plist.unlink()
    return True


# ── cron ────────────────────────────────────────────────────────────────────

def _crontab() -> list[str]:
    result = _run(["crontab", "-l"])
    return result.stdout.splitlines() if not result.returncode else []


def _write_crontab(lines: list[str]) -> None:
    _checked(["crontab", "-"], text="".join(f"{line}\n" for line in lines))


def _install_cron(command: list[str], env: dict, minutes: int, log: Path) -> None:
    words = ["env", *(f"{name}={value}" for name, value in env.items()), *command]
    line = f"*/{minutes} * * * * {shlex.join(words)} >> {shlex.quote(str(log))} 2>&1"
    kept = [entry for entry in _crontab() if CRON_MARK not in entry]
    _write_crontab([*kept, f"{line.replace('%', chr(92) + '%')} {CRON_MARK}"])


def _remove_cron() -> bool:
    lines = _crontab()
    kept = [entry for entry in lines if CRON_MARK not in entry]
    if len(kept) == len(lines):
        return False
    _write_crontab(kept)
    return True


# ── whichever this computer has ─────────────────────────────────────────────

def install(command: list[str], env: dict, log: Path, *, minutes: int = 15,
            unattended: bool = False) -> str:
    """Start the schedule, replacing an earlier one; return what runs it."""
    remove()
    log.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        _install_launchd(command, env, minutes, log)
        return "launchd"
    if _systemd_usable(unattended):
        _install_systemd(command, env, minutes)
        return "systemd timer"
    if shutil.which("crontab"):
        _install_cron(command, env, minutes, log)
        return "cron"
    raise ValueError("automatic updates need systemd, launchd or cron; install cron and run again")


def installed() -> str | None:
    """What runs the schedule now, or ``None``."""
    if sys.platform == "darwin":
        return "launchd" if _plist().exists() else None
    if sys.platform.startswith("linux") and (_systemd()[0] / f"{UNIT}.timer").exists():
        return "systemd timer"
    if shutil.which("crontab") and any(CRON_MARK in line for line in _crontab()):
        return "cron"
    return None


def remove() -> bool:
    """Stop the schedule; say whether there was one."""
    found = False
    if sys.platform == "darwin":
        found = _remove_launchd()
    elif sys.platform.startswith("linux"):
        found = _remove_systemd()
    if shutil.which("crontab"):
        found = _remove_cron() or found
    return found
