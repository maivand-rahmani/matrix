"""Russian voice command parser for profile linking."""

from __future__ import annotations

import re

from ..dialogue.commands import normalize_command
from .models import LINK_CODE_LENGTH

_CREATE_PHRASES = {
    "код привязки",
    "код привязки профиля",
    "дай код привязки",
    "создай код привязки",
    "создать код привязки",
    "сгенерируй код привязки",
    "новый код привязки",
    "получить код привязки",
    "получи код привязки",
    "покажи код привязки",
    "код для привязки",
    "привязка профиля",
}

_UNLINK_RE = re.compile(
    r"^(?:отвязать|отвяжи|отключить|отключи)"
    r"(?:\s+(?:профиль|аккаунт|привязку|привязка|канал"
    r"|телеграм|telegram|яндекс|yandex))?$"
)

_PROFILE_PHRASES = {
    "мой профиль",
    "покажи профиль",
    "профиль",
    "статус привязки",
    "покажи привязку",
    "привязка",
    "покажи привязки",
}

_LINK_RE = re.compile(
    r"^(?:привязать|привяжи|связать|свяжи)"
    r"(?:\s+(?:профиль|код|аккаунт))?"
    r"\s+(\d[\d\s]{3,12}\d)$"
)


def parse_identity_command(
    raw: str, normalized: str | None = None
) -> dict | None:
    """Parse a Russian profile-linking command.

    Returns an action dict (``create`` / ``link`` / ``unlink`` / ``profile``)
    or ``None`` when the text is not an identity command.
    """
    source = normalized if normalized and str(normalized).strip() else raw
    norm = normalize_command(str(source or ""))
    if not norm:
        return None

    if norm in _CREATE_PHRASES:
        return {"action": "create"}

    if _UNLINK_RE.match(norm):
        return {"action": "unlink"}

    if norm in _PROFILE_PHRASES:
        return {"action": "profile"}

    match = _LINK_RE.match(norm)
    if match is not None:
        digits = "".join(ch for ch in match.group(1) if ch.isdigit())
        if len(digits) == LINK_CODE_LENGTH:
            return {"action": "link", "code": digits}
    return None


# Friendly alias used by some callers.
parse_link_command = parse_identity_command

__all__ = ["parse_identity_command", "parse_link_command"]
