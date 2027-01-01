"""Forward owner CLI commands through the operator's existing SSH account."""

from __future__ import annotations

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
            ["ssh", "-t" if use_tty else "-T", "--", destination, command], check=False,
        )
        return result.returncode
    except FileNotFoundError:
        print("error: install an SSH client to run commands on the main Matrix", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
