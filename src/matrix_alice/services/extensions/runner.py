"""Run an extension's program: one JSON request in, one JSON answer out."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile

API_VERSION = 1
MAX_OUTPUT = 200_000
# The only things a program inherits; keys are added one by one, when declared.
_INHERITED = ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE")


class RunError(RuntimeError):
    pass


def clean_env(extra: dict) -> dict:
    env = {name: os.environ[name] for name in _INHERITED if name in os.environ}
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra)
    return env


def run_process(command: list, request: dict, *, cwd: str, env: dict, timeout: float) -> dict:
    payload = json.dumps({"api": API_VERSION, **request}, ensure_ascii=False)
    # Output goes to a file so that a runaway program cannot fill the memory.
    with tempfile.TemporaryFile() as out:
        try:
            process = subprocess.run(
                command, input=payload.encode(), stdout=out, stderr=subprocess.DEVNULL,
                cwd=cwd, env=env, timeout=timeout, check=False,
            )
        except subprocess.TimeoutExpired:
            raise RunError(f"the program did not answer in {int(timeout)} s") from None
        except OSError as exc:
            raise RunError(f"the program did not start: {exc}") from exc
        out.seek(0)
        raw = out.read(MAX_OUTPUT + 1)
    if process.returncode != 0:
        raise RunError(f"the program failed with code {process.returncode}")
    if len(raw) > MAX_OUTPUT:
        raise RunError("the answer is too long")
    try:
        answer = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        raise RunError("the answer is not JSON") from None
    if not isinstance(answer, dict):
        raise RunError("the answer is not a JSON object")
    if answer.get("ok") is False:
        raise RunError(str(answer.get("error") or answer.get("result") or "failed")[:500])
    return answer
