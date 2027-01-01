"""Callback data encoding/validation and inline keyboard builders."""

from __future__ import annotations

MAX_CALLBACK_DATA_BYTES = 64
MAX_BUTTON_TEXT = 64


def is_valid_callback_data(data) -> bool:
    """Return True when callback data fits Telegram's 1-64 byte limit."""
    raw = str(data or "")
    if not raw or "\x00" in raw:
        return False
    return len(raw.encode("utf-8")) <= MAX_CALLBACK_DATA_BYTES


def make_static(*parts) -> str:
    """Join static callback parts with ':' and validate the encoded size."""
    cleaned = []
    for part in parts:
        value = str(part if part is not None else "").strip()
        if ":" in value:
            value = value.replace(":", "_")
        cleaned.append(value)
    data = ":".join(cleaned)
    if not is_valid_callback_data(data):
        raise ValueError("callback_data must be 1-64 bytes")
    return data


def parse_callback_data(data) -> dict:
    """Classify callback data as legacy, opaque action or static parts."""
    raw = str(data or "")
    if not is_valid_callback_data(raw):
        return {"kind": "invalid", "value": raw, "parts": []}
    if raw in ("confirm", "decline"):
        return {"kind": "legacy", "value": raw, "parts": [raw]}
    if raw.startswith("act:"):
        token = raw[4:]
        if not token:
            return {"kind": "invalid", "value": raw, "parts": []}
        return {
            "kind": "action",
            "value": raw,
            "token": token,
            "parts": ["act", token],
        }
    parts = raw.split(":")
    return {
        "kind": "static",
        "value": raw,
        "prefix": parts[0] if parts else "",
        "parts": parts,
    }


def callback_button(label, callback_data) -> dict:
    data = str(callback_data or "")
    if not is_valid_callback_data(data):
        raise ValueError("callback_data must be 1-64 bytes")
    return {
        "text": str(label or "•")[:MAX_BUTTON_TEXT],
        "callback_data": data,
    }


def url_button(label, url) -> dict:
    return {"text": str(label or "•")[:MAX_BUTTON_TEXT], "url": str(url or "")}


def webapp_button(label, url) -> dict:
    return {
        "text": str(label or "•")[:MAX_BUTTON_TEXT],
        "web_app": {"url": str(url or "")},
    }


def copy_text_button(label, text) -> dict:
    return {
        "text": str(label or "•")[:MAX_BUTTON_TEXT],
        "copy_text": {"text": str(text or "")},
    }


def button(label, callback_data) -> dict:
    """Alias kept for readability in command handlers."""
    return callback_button(label, callback_data)


def inline_keyboard(rows) -> dict:
    """Build an inline keyboard from rows of tuples or button dicts."""
    keyboard = []
    for row in rows or ():
        buttons = []
        for item in row or ():
            if isinstance(item, dict):
                if item.get("text") or item.get("callback_data"):
                    buttons.append(dict(item))
                continue
            try:
                label, data = item
            except (TypeError, ValueError):
                continue
            if label is None and data is None:
                continue
            label = str(label if label is not None else "")
            data = str(data if data is not None else "")
            if not label and not data:
                continue
            buttons.append({"text": label, "callback_data": data})
        if buttons:
            keyboard.append(buttons)
    return {"inline_keyboard": keyboard}


def reply_keyboard(rows, *, resize: bool = True, one_time: bool = False) -> dict:
    keyboard = []
    for row in rows or ():
        buttons = []
        for item in row or ():
            label = str(item or "").strip()
            if label:
                buttons.append({"text": label[:MAX_BUTTON_TEXT]})
        if buttons:
            keyboard.append(buttons)
    payload = {"keyboard": keyboard, "resize_keyboard": bool(resize)}
    if one_time:
        payload["one_time_keyboard"] = True
    return payload
