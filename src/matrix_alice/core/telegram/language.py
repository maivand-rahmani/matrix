"""Which language a chat is speaking: Russian or English."""

from __future__ import annotations

import re

# Code, links, commands and mentions say nothing about the language.
_SKIP_RE = re.compile(r"```.*?```|`[^`]*`|https?://\S+|(?<!\S)[/@#]\S+", re.DOTALL)
_CYRILLIC_RE = re.compile(r"[а-яё]+", re.IGNORECASE)
_LATIN_RE = re.compile(r"[a-z]+", re.IGNORECASE)
_RUSSIAN_CODES = ("ru", "uk", "be", "kk")
# Typed the same way whatever language the chat is in.
_NEUTRAL_RE = re.compile(r"\b(?:ok|okay|ок)\b", re.IGNORECASE)


def detect_language(text) -> str:
    """``"ru"``, ``"en"`` or ``""`` when the text has no words."""
    cleaned = _NEUTRAL_RE.sub(" ", _SKIP_RE.sub(" ", str(text or "")))
    russian = len(_CYRILLIC_RE.findall(cleaned))
    english = len(_LATIN_RE.findall(cleaned))
    if not russian and not english:
        return ""
    # Russian messages often carry English names of tools, songs and files.
    return "ru" if russian and russian * 2 >= english else "en"


def from_language_code(code) -> str:
    """The same two answers for a Telegram ``language_code``."""
    value = str(code or "").strip().casefold().split("-")[0]
    if not value:
        return ""
    return "ru" if value in _RUSSIAN_CODES else "en"
