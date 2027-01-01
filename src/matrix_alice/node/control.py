"""Forward owner CLI commands through the operator's existing SSH account."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys

LOCAL_NODE_ACTIONS = {"connect", "start", "join", "run", "allow", "deny", "status", "main"}
_DESTINATION = re.compile(r"(?:[A-Za-z0-9_.-]+@)?[A-Za-z0-9][A-Za-z0-9_.-]*")


def validate_destination(destination: str) -> str:
    if destination and not _DESTINATION.fullmatch(destination):
        raise ValueError("use an SSH host alias or user@host")
    return destination


def _reuse_options() -> list[str]:
    """Let one SSH login serve the next commands too, which skips the slow handshake.

    The connection stays open for two minutes. Windows' OpenSSH cannot share one,
    and ``MATRIX_SSH_REUSE=0`` turns this off.
    """
    folder = os.path.expanduser("~/.ssh")
    path = os.path.join(folder, "matrix-%C")
    # %C becomes 40 characters, ssh adds 17 more, and a socket path has a limit.
    longest = len(os.fsencode(path)) - len("%C") + 40 + 17
    if (os.name == "nt" or os.environ.get("MATRIX_SSH_REUSE") == "0"
            or not os.path.isdir(folder) or longest > 103):
        return []
    return [
        "-o", "ControlMaster=auto",
        "-o", f"ControlPath={path}",
        "-o", "ControlPersist=120",
        # A connection that died, say while the computer slept, is dropped soon.
        "-o", "ServerAliveInterval=5",
        "-o", "ServerAliveCountMax=2",
    ]


def run_script(destination: str, script: str, arguments: list[str], env: dict) -> int:
    """Run a shell script on the main server, with a terminal for sudo when there is one."""
    destination = validate_destination(destination)
    command = shlex.join(
        ["env", *(f"{key}={value}" for key, value in env.items()),
         "bash", "-c", script, "matrix-update", *arguments]
    )
    use_tty = sys.stdin.isatty() and sys.stdout.isatty() and env.get("MATRIX_JSON") != "1"
    try:
        result = subprocess.run(
            ["ssh", "-t" if use_tty else "-T", "--", destination, command], check=False,
        )
    except FileNotFoundError:
        print("error: install an SSH client to reach the main Matrix", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    if result.returncode == 255:
        print(f"error: could not reach {destination} over SSH\n  try: ssh {destination}",
              file=sys.stderr)
    return result.returncode


def forward(destination: str, argv: list[str], *, tty: bool = False) -> int:
    destination = validate_destination(destination)
    arguments = shlex.join(argv)
    # Non-interactive shells often leave the user-local bin directory off PATH.
    command = (
        'export MATRIX_CLI_LOCAL=1; '
        'if [ -x "$HOME/.local/bin/matrix" ]; then '
        f'exec "$HOME/.local/bin/matrix" {arguments}; fi; exec matrix {arguments}'
    )
    try:
        use_tty = tty and sys.stdin.isatty() and sys.stdout.isatty()
        result = subprocess.run(
            ["ssh", "-t" if use_tty else "-T", *_reuse_options(), "--", destination, command],
            check=False,
        )
        if result.returncode == 255:
            print(f"error: could not reach {destination} over SSH\n  try: ssh {destination}",
                  file=sys.stderr)
        elif result.returncode == 127:
            print(f"error: there is no `matrix` command on {destination}\n"
                  "  try: matrix update main", file=sys.stderr)
        return result.returncode
    except FileNotFoundError:
        print("error: install an SSH client to run commands on the main Matrix", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
