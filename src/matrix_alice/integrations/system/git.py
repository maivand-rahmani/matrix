"""Run Git in one folder."""

from __future__ import annotations

import subprocess


def git(folder, *args: str) -> str:
    """The command's output. Errors name no URL: one may carry a token."""
    try:
        result = subprocess.run(
            ["git", "-C", str(folder), *args], stdin=subprocess.DEVNULL, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=300, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"`git {args[0]}` could not run: {type(exc).__name__}") from exc
    if result.returncode:
        raise ValueError(f"`git {args[0]}` failed with exit code {result.returncode}")
    return result.stdout.strip()
