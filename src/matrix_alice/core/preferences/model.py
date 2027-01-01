"""Pure user-preference data model, command parser and prompt helpers.

Nothing in this module performs I/O: it only transforms strings, datetimes
and the immutable :class:`UserPreferences` value object.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, available_timezones

RESPONSE_STYLES = ("short", "normal", "detailed")
DEFAULT_TIMEZONE = "UTC"


@dataclass(frozen=True)
class UserPreferences:
    """Per-user dialogue preferences (all fields have safe defaults)."""

    response_style: str = "normal"
    avoid_tech: bool = False
    prefer_telegram: bool = False
    quiet: bool = False
    quiet_start: str = ""
    quiet_end: str = ""
    timezone: str = ""


def normalize_command(text: str) -> str:
    """Lowercase, normalize ё, replace punctuation with spaces and collapse."""
    text = (text or "").lower().replace("ё", "е")
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def _build_simple_commands() -> dict[str, dict[str, object]]:
    commands: dict[str, dict[str, object]] = {}

    def add(phrases, updates):
        for phrase in phrases:
            commands[phrase] = updates

    add(
        (
            "коротко",
            "отвечай коротко",
            "покороче",
            "говори коротко",
            "отвечай кратко",
        ),
        {"response_style": "short"},
    )
    add(
        (
            "подробно",
            "отвечай подробно",
            "поподробнее",
            "говори подробно",
            "отвечай развернуто",
        ),
        {"response_style": "detailed"},
    )
    add(
        ("отвечай обычно", "обычный стиль"),
        {"response_style": "normal"},
    )
    add(
        ("без технических деталей", "простыми словами", "без терминов"),
        {"avoid_tech": True},
    )
    add(
        ("с деталями", "с техническими деталями", "можно с терминами"),
        {"avoid_tech": False},
    )
    add(
        (
            "пиши в телеграм",
            "отвечай в телеграм",
            "переключи на телеграм",
            "пиши в telegram",
            "отвечай в telegram",
            "переключи на telegram",
        ),
        {"prefer_telegram": True},
    )
    add(
        (
            "отвечай голосом",
            "не пиши в телеграм",
            "верни голос",
            "не пиши в telegram",
        ),
        {"prefer_telegram": False},
    )
    add(
        ("тихий режим", "помолчи", "без звука"),
        {"quiet": True},
    )
    add(
        ("включи звук", "говори вслух", "можно говорить"),
        {"quiet": False},
    )
    add(
        ("выключи тихие часы", "отключи тихие часы"),
        {"quiet_start": "", "quiet_end": ""},
    )
    return commands


_SIMPLE_COMMANDS = _build_simple_commands()

# Works on normalized text (punctuation becomes spaces, so "23:30" -> "23 30")
# and also tolerates a directly supplied "23:30" form.
_QUIET_HOURS_RE = re.compile(
    r"^тихие часы с (\d{1,2})(?:[ :](\d{1,2}))? "
    r"до (\d{1,2})(?:[ :](\d{1,2}))?$"
)


def _format_hhmm(hour_raw: str, minute_raw: str | None) -> str | None:
    hour = int(hour_raw)
    minute = int(minute_raw) if minute_raw is not None else 0
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


_TZ_ALIASES = {
    "utc": "UTC",
    "gmt": "UTC",
    "z": "UTC",
    "гмт": "UTC",
    "москва": "Europe/Moscow",
    "мск": "Europe/Moscow",
    "moscow": "Europe/Moscow",
    "лондон": "Europe/London",
    "london": "Europe/London",
    "берлин": "Europe/Berlin",
    "berlin": "Europe/Berlin",
    "нью йорк": "America/New_York",
    "new york": "America/New_York",
    "токио": "Asia/Tokyo",
    "tokyo": "Asia/Tokyo",
    "владивосток": "Asia/Vladivostok",
    "vladivostok": "Asia/Vladivostok",
    "екатеринбург": "Asia/Yekaterinburg",
    "yekaterinburg": "Asia/Yekaterinburg",
    "новосибирск": "Asia/Novosibirsk",
    "novosibirsk": "Asia/Novosibirsk",
    "калининград": "Europe/Kaliningrad",
    "kaliningrad": "Europe/Kaliningrad",
}

_OFFSET_TZ_RE = re.compile(
    r"^(?:utc|gmt)\s*([+-])\s*(\d{1,2})(?:\s*:\s*|\s+)?(\d{2})?$"
)
_OFFSET_CANONICAL_RE = re.compile(r"^UTC([+-])(\d{2}):(\d{2})$")


def _tz_key(value) -> str:
    text = str(value or "").lower().replace("ё", "е").replace("_", " ")
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


@lru_cache(maxsize=1)
def _timezone_maps():
    exact: dict[str, str] = {}
    lookup: dict[str, str] = {}
    try:
        names = available_timezones()
    except Exception:
        names = set()
    for name in names:
        exact.setdefault(name.casefold(), name)
        lookup.setdefault(_tz_key(name), name)
    return exact, lookup


def canonical_timezone_name(value) -> str | None:
    """Return a canonical IANA/fixed-offset timezone name or ``None``."""
    if value is None:
        return None
    text = " ".join(str(value).strip().strip('"\'«»').split())
    if not text:
        return None
    key = _tz_key(text)
    alias = _TZ_ALIASES.get(key)
    if alias is not None:
        return alias
    match = _OFFSET_TZ_RE.match(text.lower())
    if match is not None:
        sign = match.group(1)
        hours = int(match.group(2))
        minutes = int(match.group(3) or 0)
        if hours > 23 or minutes > 59:
            return None
        return f"UTC{sign}{hours:02d}:{minutes:02d}"
    exact, lookup = _timezone_maps()
    found = exact.get(text.casefold()) or lookup.get(key)
    if found:
        return found
    try:
        ZoneInfo(text)
        return text
    except Exception:
        return None


# Convenient alias.
normalize_timezone_name = canonical_timezone_name


def timezone_from_name(value):
    """Resolve a timezone name into a ``tzinfo`` object or ``None``."""
    canonical = canonical_timezone_name(value)
    if canonical is None:
        return None
    match = _OFFSET_CANONICAL_RE.match(canonical)
    if match is not None:
        sign = match.group(1)
        hours = int(match.group(2))
        minutes = int(match.group(3))
        delta = timedelta(hours=hours, minutes=minutes)
        if sign == "-":
            delta = -delta
        return timezone(delta, canonical)
    try:
        return ZoneInfo(canonical)
    except Exception:
        if canonical == "UTC":
            return timezone.utc
        return None


_TZ_SHOW_PHRASES = {
    "часовой пояс",
    "часовой пояс покажи",
    "покажи часовой пояс",
    "какой у меня часовой пояс",
    "какой часовой пояс",
    "часовой пояс какой",
    "мой часовой пояс",
    "покажи мой часовой пояс",
    "скажи часовой пояс",
    "часовой пояс скажи",
    "текущий часовой пояс",
    "покажи текущий часовой пояс",
}

_TZ_RESET_PHRASES = {
    "часовой пояс сбрось",
    "сбрось часовой пояс",
    "сбросить часовой пояс",
    "часовой пояс сбросить",
    "сбрось мой часовой пояс",
    "часовой пояс по умолчанию",
    "часовой пояс убери",
    "убери часовой пояс",
    "часовой пояс очисти",
    "очисти часовой пояс",
}

_TZ_ASSIGN_RE = re.compile(
    r"^\s*(?:(?:установи|поставь|задай|измени|поменяй|смени|включи)\s+)?"
    r"(?:мне\s+|мой\s+)?часовой\s+пояс\b[\s:,\-–—]*(.*)$",
    re.IGNORECASE,
)


def is_timezone_show_command(
    raw: str, normalized: str | None = None
) -> bool:
    raw_norm = normalize_command(str(raw or ""))
    norm_norm = normalize_command(str(normalized or ""))
    return raw_norm in _TZ_SHOW_PHRASES or norm_norm in _TZ_SHOW_PHRASES


def parse_timezone_command(
    raw: str, normalized: str | None = None
) -> dict | None:
    """Parse Russian timezone commands.

    Returns ``{"action": "set", "timezone": name}``,
    ``{"action": "reset"}``, ``{"action": "show"}`` or ``None``.
    """
    raw_norm = normalize_command(str(raw or ""))
    norm_norm = normalize_command(str(normalized or ""))
    if raw_norm in _TZ_RESET_PHRASES or norm_norm in _TZ_RESET_PHRASES:
        return {"action": "reset"}
    if is_timezone_show_command(raw, normalized):
        return {"action": "show"}

    source = str(raw or "").strip()
    if not source:
        source = str(normalized or "").strip()
    if not source:
        return None
    match = _TZ_ASSIGN_RE.match(source)
    if match is None and raw:
        # Fallback for callers that only pass normalized text.
        match = _TZ_ASSIGN_RE.match(str(normalized or ""))
    if match is None:
        return None
    tail = (match.group(1) or "").strip(" \t,.;:!?—-–\"'«»")
    if not tail:
        return None
    tail_norm = normalize_command(tail)
    if tail_norm in (
        "сбрось",
        "сбросить",
        "сброс",
        "убери",
        "очисти",
        "по умолчанию",
    ):
        return {"action": "reset"}
    if tail_norm in ("покажи", "скажи", "какой", "какой у меня"):
        return {"action": "show"}
    canonical = canonical_timezone_name(tail)
    if canonical is None:
        return None
    return {"action": "set", "timezone": canonical}


def parse_preference_command(
    raw: str, normalized: str | None = None
) -> dict | None:
    """Parse a Russian preference command into a field-update dict.

    Returns ``None`` when the text is not a preference command.  Exact
    ``"подробнее"`` is intentionally not a style command: in conversation it
    asks for more detail about the previous answer.
    """
    source = normalized if normalized and normalized.strip() else raw
    norm = normalize_command(source)
    if not norm:
        return None

    timezone_command = parse_timezone_command(raw, normalized)
    if timezone_command is not None:
        action = timezone_command.get("action")
        if action == "set":
            return {"timezone": timezone_command["timezone"]}
        if action == "reset":
            return {"timezone": ""}
        # Show commands are handled directly by PreferenceService.
        return None

    simple = _SIMPLE_COMMANDS.get(norm)
    if simple is not None:
        return dict(simple)

    if norm.startswith("тихие часы"):
        match = _QUIET_HOURS_RE.match(norm)
        if match is None:
            return None
        start = _format_hhmm(match.group(1), match.group(2))
        end = _format_hhmm(match.group(3), match.group(4))
        if start is None or end is None:
            return None
        return {"quiet_start": start, "quiet_end": end}

    return None


def _parse_hhmm(value: str) -> int | None:
    match = re.match(r"^(\d{1,2}):(\d{1,2})$", (value or "").strip())
    if match is None:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2))
    if not (0 <= hour <= 23) or not (0 <= minute <= 59):
        return None
    return hour * 60 + minute


def is_quiet_now(prefs: UserPreferences, now_local: datetime) -> bool:
    """Whether quiet mode applies at the given local datetime."""
    if prefs.quiet:
        return True
    start = _parse_hhmm(prefs.quiet_start)
    end = _parse_hhmm(prefs.quiet_end)
    if start is None or end is None:
        return False
    minute = now_local.hour * 60 + now_local.minute
    if start <= end:
        return start <= minute < end
    return minute >= start or minute < end


def style_instruction(prefs: UserPreferences) -> str:
    """Return the Russian prompt suffix for the user's style preferences."""
    parts: list[str] = []
    if prefs.response_style == "short":
        parts.append("Стиль ответа: коротко, 1–2 предложения.")
    elif prefs.response_style == "detailed":
        parts.append("Стиль ответа: подробно, но по делу.")
    if prefs.avoid_tech:
        parts.append(
            "Говори простыми словами, без технических терминов, имён и чисел, "
            "если пользователь не просил."
        )
    return " ".join(parts)


def describe(prefs: UserPreferences) -> str:
    """Compact human-readable summary of the preferences (Russian)."""
    style = {
        "short": "коротко",
        "normal": "обычно",
        "detailed": "подробно",
    }.get(prefs.response_style, "обычно")
    parts = [f"Стиль ответа: {style}"]
    parts.append(
        "без технических деталей"
        if prefs.avoid_tech
        else "с техническими деталями"
    )
    parts.append(
        "ответы в Telegram" if prefs.prefer_telegram else "ответы голосом"
    )
    if prefs.quiet:
        parts.append("тихий режим включён")
    elif prefs.quiet_start and prefs.quiet_end:
        parts.append(f"тихие часы с {prefs.quiet_start} до {prefs.quiet_end}")
    else:
        parts.append("тихие часы выключены")
    if prefs.timezone:
        parts.append(f"часовой пояс: {prefs.timezone}")
    return "; ".join(parts) + "."
