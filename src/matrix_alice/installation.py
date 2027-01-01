"""Where this copy of Matrix lives and how it runs on this computer.

The commands use this so nobody has to say it: which settings file to read,
how to start the server, where its logs are and what an update must restart.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

#: The folder holding ``src/`` for a checkout or a copied deployment.
ROOT = Path(__file__).resolve().parents[2]

# The layouts scripts/deploy_new.sh and scripts/deploy.sh put on a server.
STAGED_DIR = Path("/srv/services/matrix-alice")
LEGACY_DIR = Path("/opt/matrix-alice")
SYSTEM_UNIT = Path("/etc/systemd/system/matrix-alice.service")
SYSTEM_ENV = Path("/etc/matrix-alice.env")


def is_checkout(root: Path | None = None) -> bool:
    root = root or ROOT
    return (root / ".git").exists() and (root / "src/matrix_alice/cli.py").is_file()


def server_here() -> bool:
    """This computer runs a Matrix server installed by one of the server scripts."""
    return os.name == "posix" and any(
        path.exists()
        for path in (STAGED_DIR / "compose.yaml", LEGACY_DIR / "src", SYSTEM_UNIT)
    )


def uses_system_unit(root: Path) -> bool:
    """The system service runs the server from this folder."""
    try:
        return f"WorkingDirectory={root}" in SYSTEM_UNIT.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return False


def compose_checkout(root: Path | None = None) -> bool:
    """A checkout whose server runs in Docker Compose (``./install.sh``)."""
    root = root or ROOT
    if not ((root / ".env").is_file() and (root / "compose.yaml").is_file()):
        return False
    if not shutil.which("docker"):
        return False
    try:
        found = subprocess.run(
            ["docker", "compose", "ps", "-a", "-q", "app"], cwd=root, check=False,
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return found.returncode == 0 and bool(found.stdout.strip())


def env_file() -> Path | None:
    """The settings file of this installation, when there is an obvious one."""
    named = os.environ.get("MATRIX_ENV_FILE")
    if named is not None:
        # Empty switches the search off.
        return Path(named) if named else None
    candidates = [ROOT / ".env"] if is_checkout() else []
    for path in (*candidates, SYSTEM_ENV):
        if path.is_file() and os.access(path, os.R_OK):
            return path
    return None


def start_hint(prog: str) -> str:
    """The command that starts the server on this computer."""
    if (STAGED_DIR / "compose.yaml").exists():
        return "sudo -u deploy /srv/bin/svc up matrix-alice"
    if SYSTEM_UNIT.exists():
        return "sudo systemctl start matrix-alice"
    if compose_checkout():
        return f"cd {ROOT} && docker compose up -d"
    return f"{prog} start"


def log_command(lines: int, follow: bool) -> list[str] | None:
    """How to read the server's log when it is not in a plain file."""
    tail = ["-f"] if follow else []
    if (STAGED_DIR / "compose.yaml").exists():
        return ["sudo", "-u", "deploy", "/srv/bin/svc", "logs", "matrix-alice"]
    if SYSTEM_UNIT.exists() and shutil.which("journalctl"):
        return ["journalctl", "-u", "matrix-alice", "-n", str(lines), *tail]
    if compose_checkout():
        return ["docker", "compose", "--project-directory", str(ROOT),
                "logs", "--tail", str(lines), *tail, "app"]
    return None
