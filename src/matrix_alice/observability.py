"""Small shared utility layer: trace-aware logging and secret reading."""

from __future__ import annotations

import contextvars
import uuid
from contextlib import contextmanager
from datetime import datetime

_TRACE_ID: contextvars.ContextVar[str] = contextvars.ContextVar(
    "matrix_alice_trace_id", default=""
)


def new_trace_id() -> str:
    """Return a short random trace identifier for one request."""
    return uuid.uuid4().hex[:12]


def get_trace_id() -> str:
    return _TRACE_ID.get() or ""


def set_trace_id(trace_id: str = "") -> contextvars.Token:
    return _TRACE_ID.set(str(trace_id or ""))


def reset_trace_id(token: contextvars.Token) -> None:
    try:
        _TRACE_ID.reset(token)
    except Exception:
        pass


@contextmanager
def trace_scope(trace_id: str = ""):
    """Bind a trace id for logs emitted inside the block."""
    token = set_trace_id(trace_id or new_trace_id())
    try:
        yield get_trace_id()
    finally:
        reset_trace_id(token)


def _redact(text: str) -> str:
    try:
        from .core.safety.redaction import redact_text

        return redact_text(text)
    except Exception:
        return text


def log(*parts):
    """Print a timestamped, trace-aware and secret-redacted log line."""
    timestamp = datetime.now().isoformat(timespec="seconds")
    message = _redact(" ".join(str(part) for part in parts))
    trace_id = get_trace_id()
    prefix = f"[{timestamp}]"
    if trace_id:
        prefix += f" [trace={trace_id}]"
    print(prefix, message, flush=True)


def read_secret(path: str) -> str:
    """Read a secret file; log and return an empty string when absent."""
    try:
        with open(path) as fh:
            return fh.read().strip()
    except OSError as exc:
        log("secret read failed", path, exc)
        return ""


def read_secret_optional(path: str) -> str:
    """Read an optional secret; missing files are silently ignored."""
    try:
        with open(path) as fh:
            return fh.read().strip()
    except OSError:
        return ""
