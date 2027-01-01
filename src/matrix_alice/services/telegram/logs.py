"""Reading a service log for the /logs command."""

from __future__ import annotations

import os

from ...core.safety.redaction import redact_text


def read_log_tail(path, lines=60, *, max_bytes: int = 262144):
    """Read and redact the last ``lines`` of a log file.

    Returns ``(text, error)``; ``error`` is empty on success.  Never raises.
    """
    raw_path = str(path or "").strip()
    if not raw_path:
        return "", "Путь к логу не настроен."
    try:
        line_limit = max(1, min(1000, int(lines or 60)))
    except (TypeError, ValueError):
        line_limit = 60
    try:
        if not os.path.isfile(raw_path):
            return "", f"Файл лога недоступен: {raw_path}"
        size = os.path.getsize(raw_path)
        with open(raw_path, "rb") as fh:
            if size > max_bytes:
                fh.seek(max(0, size - max_bytes))
                fh.readline()
            data = fh.read()
        text = data.decode("utf-8", errors="replace")
        selected = text.splitlines()[-line_limit:]
        cleaned = redact_text("\n".join(selected)).strip()
        return cleaned, ""
    except OSError as exc:
        return "", f"Не удалось прочитать лог: {exc.__class__.__name__}"
