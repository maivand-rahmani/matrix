"""Pure Russian date/time parsing for reminders, events and day ranges.

No I/O and no global state: every function takes the current unix timestamp
and timezone name explicitly, which keeps the parser trivially testable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

DEFAULT_TZ = "Europe/Moscow"

REMINDER_KINDS = ("once", "daily", "weekly", "weekdays")

DEFAULT_REMINDER_TEXT = "Напоминание"
DEFAULT_EVENT_TITLE = "Встреча"
DEFAULT_EVENT_DURATION = 3600.0

_DAY_OFFSETS = {"сегодня": 0, "завтра": 1, "послезавтра": 2}

_REMINDER_LEADS = {"напомни", "напомнить", "напоминай", "напоминать"}

_NUMBER_WORDS = {
    "ноль": 0,
    "один": 1,
    "одна": 1,
    "одну": 1,
    "одно": 1,
    "два": 2,
    "две": 2,
    "три": 3,
    "четыре": 4,
    "пять": 5,
    "шесть": 6,
    "семь": 7,
    "восемь": 8,
    "девять": 9,
    "десять": 10,
    "одиннадцать": 11,
    "двенадцать": 12,
    "тринадцать": 13,
    "четырнадцать": 14,
    "пятнадцать": 15,
    "шестнадцать": 16,
    "семнадцать": 17,
    "восемнадцать": 18,
    "девятнадцать": 19,
    "двадцать": 20,
    "тридцать": 30,
    "сорок": 40,
    "пятьдесят": 50,
}

_WEEKDAY_ACC = {
    "понедельник": 0,
    "вторник": 1,
    "среду": 2,
    "четверг": 3,
    "пятницу": 4,
    "субботу": 5,
    "воскресенье": 6,
}

_WEEKDAY_PL = {
    "понедельникам": 0,
    "вторникам": 1,
    "средам": 2,
    "четвергам": 3,
    "пятницам": 4,
    "субботам": 5,
    "воскресеньям": 6,
}

_TIME_RE = re.compile(
    r"(?<!\w)в\s+(\d{1,2})(?:\s+(\d{2}))?"
    r"(?:\s+(утра|вечера|дня|ночи))?(?!\w)"
)
_DATE_RE = re.compile(r"(?<!\w)(послезавтра|сегодня|завтра)(?!\w)")
_EVENT_PREFIX_RE = re.compile(
    r"(?<!\w)(?:добавь\s+(?:встречу|событие)"
    r"|запланируй(?:\s+(?:встречу|событие|дело))?)(?!\w)"
)

_DIGEST_STEMS = ("сводк", "дайджест")
_AGENT_STEMS = (
    "провер",
    "сдела",
    "запуст",
    "выполн",
    "отправ",
    "созда",
    "напиш",
    "агент",
)


@dataclass
class ParsedReminder:
    """Normalized reminder understood from a spoken Russian command."""

    text: str
    kind: str
    run_at: float
    time_of_day: str = ""
    weekdays: tuple[int, ...] = ()
    action_kind: str = "notify"


# ---------------------------------------------------------------------------
# Low-level helpers
# ---------------------------------------------------------------------------


def _zone(tz_name: str | None):
    try:
        return ZoneInfo(tz_name or DEFAULT_TZ)
    except Exception:
        try:
            return ZoneInfo(DEFAULT_TZ)
        except Exception:
            from datetime import timezone

            return timezone.utc


def _localize(now: float, tz_name: str = DEFAULT_TZ) -> datetime:
    """Convert a unix timestamp into a timezone-aware local datetime."""
    return datetime.fromtimestamp(float(now), tz=_zone(tz_name))


def _mask(raw: str) -> str:
    """Lowercase, normalize ё and turn punctuation into spaces.

    Character positions are preserved so regex spans found on the masked text
    can be sliced straight out of the original string (keeping its casing).
    """
    low = str(raw).lower().replace("ё", "е")
    return "".join(ch if (ch.isalnum() or ch.isspace()) else " " for ch in low)


def _tokens(masked: str):
    return [
        (m.group(0), m.start(), m.end())
        for m in re.finditer(r"\S+", masked)
    ]


def _remaining_text(raw: str, spans) -> str:
    """Original text with the given spans blanked out and trimmed."""
    keep = [True] * len(raw)
    for start, end in spans:
        for idx in range(max(0, int(start)), min(len(raw), int(end))):
            keep[idx] = False
    chars = [ch if keep[i] else " " for i, ch in enumerate(raw)]
    text = re.sub(r"\s+", " ", "".join(chars))
    return text.strip(" \t\n,.;:!?—-–").strip()


def _action_kind(text: str) -> str:
    low = str(text).lower().replace("ё", "е")
    if any(stem in low for stem in _DIGEST_STEMS):
        return "digest"
    if any(stem in low for stem in _AGENT_STEMS):
        return "agent"
    return "notify"


def _number_value(word: str):
    if word.isdigit():
        try:
            return int(word)
        except ValueError:
            return None
    return _NUMBER_WORDS.get(word)


def _unit_seconds(word: str):
    if word.startswith("минут") or word == "мин":
        return 60
    if word in ("час", "часа", "часов"):
        return 3600
    if word in ("день", "дня", "дней", "сутки", "суток"):
        return 86400
    if word in ("неделю", "недели", "недель"):
        return 7 * 86400
    return None


def _parse_relative(tokens, start_index):
    """Parse '<N> <unit> ...' tokens; returns (seconds, last_consumed_index)."""
    total = 0
    idx = start_index
    last = None
    while idx < len(tokens):
        word = tokens[idx][0]
        if word == "полчаса":
            total += 1800
            last = idx
            idx += 1
            continue
        value = _number_value(word)
        if value is not None and idx + 1 < len(tokens):
            unit = _unit_seconds(tokens[idx + 1][0])
            if unit is not None:
                total += value * unit
                last = idx + 1
                idx += 2
                continue
        unit = _unit_seconds(word)
        if unit is not None:
            total += unit
            last = idx
            idx += 1
            continue
        break
    if total <= 0 or last is None:
        return None
    return total, last


def _apply_period(hour: int, period: str) -> int:
    if period == "утра":
        if hour == 12:
            hour = 0
    elif period in ("вечера", "дня"):
        if hour < 12:
            hour += 12
    elif period == "ночи":
        if hour == 12:
            hour = 0
        elif 6 <= hour < 12:
            hour += 12
    return hour


def _find_time(masked: str):
    """Find 'в HH[:MM] [утра|вечера|дня|ночи]'; returns (h, m, span) | None."""
    for match in _TIME_RE.finditer(masked):
        hour = int(match.group(1))
        minute = int(match.group(2)) if match.group(2) else 0
        if hour > 23 or minute > 59:
            continue
        hour = _apply_period(hour, match.group(3) or "")
        if hour > 23:
            continue
        return hour, minute, match.span()
    return None


def _find_date(masked: str):
    match = _DATE_RE.search(masked)
    if not match:
        return None, None
    return match.span(), match.group(1)


def _match_recurring(masked: str):
    """Return (kind, weekdays, default_(h, m), span) for recurring phrases."""
    match = re.search(r"(?<!\w)по\s+будням(?!\w)", masked)
    if match:
        return "weekdays", (0, 1, 2, 3, 4), (9, 0), match.span()

    match = re.search(r"(?<!\w)по\s+выходным(?!\w)", masked)
    if match:
        return "weekdays", (5, 6), (10, 0), match.span()

    match = re.search(
        r"(?<!\w)по\s+(понедельникам|вторникам|средам|четвергам"
        r"|пятницам|субботам|воскресеньям)(?!\w)",
        masked,
    )
    if match:
        return "weekly", (_WEEKDAY_PL[match.group(1)],), (9, 0), match.span()

    match = re.search(
        r"(?<!\w)каждую\s+(понедельник|вторник|среду|четверг"
        r"|пятницу|субботу|воскресенье)(?!\w)",
        masked,
    )
    if match:
        return "weekly", (_WEEKDAY_ACC[match.group(1)],), (9, 0), match.span()

    match = re.search(r"(?<!\w)каждое\s+воскресенье(?!\w)", masked)
    if match:
        return "weekly", (6,), (9, 0), match.span()

    match = re.search(
        r"(?<!\w)каждый\s+(понедельник|вторник|четверг)(?!\w)", masked
    )
    if match:
        return "weekly", (_WEEKDAY_ACC[match.group(1)],), (9, 0), match.span()

    match = re.search(r"(?<!\w)каждое\s+утро(?!\w)", masked)
    if match:
        return "daily", (), (8, 0), match.span()

    match = re.search(r"(?<!\w)каждый\s+вечер(?!\w)", masked)
    if match:
        return "daily", (), (19, 0), match.span()

    match = re.search(r"(?<!\w)каждый\s+день(?!\w)", masked)
    if match:
        return "daily", (), (9, 0), match.span()

    return None


def _next_for_time(
    local_now: datetime,
    hour: int,
    minute: int,
    kind: str,
    weekdays=(),
) -> float:
    """First local datetime with the given wall time strictly after local_now."""
    tz = local_now.tzinfo
    now_ts = local_now.timestamp()
    allowed = None
    if kind in ("weekly", "weekdays") and weekdays:
        allowed = set(weekdays)
    for offset in range(0, 370):
        day = local_now.date() + timedelta(days=offset)
        if allowed is not None and day.weekday() not in allowed:
            continue
        candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
        ts = candidate.timestamp()
        if ts > now_ts:
            return ts
    return now_ts + 86400


def _format_time_of_day(hour: int, minute: int) -> str:
    return f"{hour:02d}:{minute:02d}"


def _parse_hhmm(value) -> tuple[int, int]:
    if not value:
        return 9, 0
    match = re.match(r"\s*(\d{1,2})(?:\D+(\d{1,2}))?", str(value))
    if not match:
        return 9, 0
    hour = int(match.group(1))
    minute = int(match.group(2)) if match.group(2) is not None else 0
    if hour > 23 or minute > 59:
        return 9, 0
    return hour, minute


def _normalize_weekdays(value) -> tuple[int, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        raw = value.strip()
        items = re.split(r"[,\s]+", raw) if raw else []
    else:
        items = list(value)
    days = []
    for item in items:
        try:
            day = int(item)
        except (TypeError, ValueError):
            continue
        if 0 <= day <= 6:
            days.append(day)
    return tuple(days)


def _field(obj, name: str, default=None):
    if isinstance(obj, dict):
        value = obj.get(name, default)
    else:
        value = getattr(obj, name, default)
    return default if value is None else value


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def parse_reminder(
    raw: str, now: float, tz_name: str = DEFAULT_TZ
) -> ParsedReminder | None:
    """Parse a spoken reminder command into a normalized ParsedReminder."""
    if raw is None or not str(raw).strip():
        return None
    raw = str(raw)
    masked = _mask(raw)
    tokens = _tokens(masked)
    if not tokens:
        return None

    remove: list[tuple[int, int]] = []
    first_index = 0
    if tokens[0][0] in _REMINDER_LEADS:
        remove.append((tokens[0][1], tokens[0][2]))
        first_index = 1
        if first_index < len(tokens) and tokens[first_index][0] == "мне":
            remove.append((tokens[first_index][1], tokens[first_index][2]))
            first_index += 1

    # --- Recurring reminders -------------------------------------------
    recurring = _match_recurring(masked)
    if recurring is not None:
        kind, weekdays, default_hm, span = recurring
        remove.append(span)
        time_found = _find_time(masked)
        if time_found is not None:
            hour, minute = time_found[0], time_found[1]
            remove.append(time_found[2])
        else:
            hour, minute = default_hm
        time_of_day = _format_time_of_day(hour, minute)
        local_now = _localize(now, tz_name)
        run_at = _next_for_time(local_now, hour, minute, kind, weekdays)
        text = _remaining_text(raw, remove) or DEFAULT_REMINDER_TEXT
        return ParsedReminder(
            text=text,
            kind=kind,
            run_at=run_at,
            time_of_day=time_of_day,
            weekdays=tuple(weekdays),
            action_kind=_action_kind(text),
        )

    # --- Relative reminders: "через 5 минут ..." -----------------------
    through_index = next(
        (i for i, token in enumerate(tokens) if token[0] == "через"), None
    )
    if through_index is not None:
        relative = _parse_relative(tokens, through_index + 1)
        if relative is not None:
            seconds, last_index = relative
            remove.append(
                (tokens[through_index][1], tokens[last_index][2])
            )
            run_at = float(now) + float(seconds)
            text = _remaining_text(raw, remove) or DEFAULT_REMINDER_TEXT
            return ParsedReminder(
                text=text,
                kind="once",
                run_at=run_at,
                action_kind=_action_kind(text),
            )

    # --- One-off reminders: optional date + optional time --------------
    date_span, date_word = _find_date(masked)
    time_found = _find_time(masked)
    if date_span is None and time_found is None:
        return None
    if date_span is not None:
        remove.append(date_span)
    if time_found is not None:
        hour, minute = time_found[0], time_found[1]
        remove.append(time_found[2])
        time_of_day = _format_time_of_day(hour, minute)
    else:
        hour, minute = 9, 0
        time_of_day = ""

    offset = _DAY_OFFSETS.get(date_word, 0)
    local_now = _localize(now, tz_name)
    day = local_now.date() + timedelta(days=offset)
    candidate = datetime(
        day.year, day.month, day.day, hour, minute, tzinfo=local_now.tzinfo
    )
    if candidate.timestamp() <= float(now):
        candidate = candidate + timedelta(days=1)
    run_at = candidate.timestamp()

    text = _remaining_text(raw, remove) or DEFAULT_REMINDER_TEXT
    return ParsedReminder(
        text=text,
        kind="once",
        run_at=run_at,
        time_of_day=time_of_day,
        action_kind=_action_kind(text),
    )


def next_occurrence(
    parsed: ParsedReminder | dict,
    after: float,
    tz_name: str = DEFAULT_TZ,
) -> float:
    """Compute the next trigger timestamp after ``after`` for a reminder."""
    kind = str(_field(parsed, "kind", "once") or "once")
    if kind not in ("daily", "weekly", "weekdays"):
        return float(_field(parsed, "run_at", after))
    hour, minute = _parse_hhmm(_field(parsed, "time_of_day", ""))
    weekdays = _normalize_weekdays(_field(parsed, "weekdays", ()))
    local_after = _localize(after, tz_name)
    if kind == "weekly" and not weekdays:
        weekdays = (local_after.weekday(),)
    elif kind == "weekdays" and not weekdays:
        weekdays = (0, 1, 2, 3, 4)
    return _next_for_time(local_after, hour, minute, kind, weekdays)


def parse_event(
    raw: str, now: float, tz_name: str = DEFAULT_TZ
) -> dict | None:
    """Parse 'добавь встречу/событие ...' into title/start_at/end_at."""
    if raw is None or not str(raw).strip():
        return None
    raw = str(raw)
    masked = _mask(raw)
    prefix = _EVENT_PREFIX_RE.search(masked)
    if not prefix:
        return None

    remove = [prefix.span()]
    date_span, date_word = _find_date(masked)
    time_found = _find_time(masked)
    if date_span is None and time_found is None:
        return None

    if date_span is not None:
        remove.append(date_span)
    if time_found is not None:
        hour, minute = time_found[0], time_found[1]
        remove.append(time_found[2])
    else:
        hour, minute = 9, 0

    offset = _DAY_OFFSETS.get(date_word, 0)
    local_now = _localize(now, tz_name)
    day = local_now.date() + timedelta(days=offset)
    candidate = datetime(
        day.year, day.month, day.day, hour, minute, tzinfo=local_now.tzinfo
    )
    if candidate.timestamp() <= float(now):
        candidate = candidate + timedelta(days=1)
    start_at = candidate.timestamp()

    title = _remaining_text(raw, remove) or DEFAULT_EVENT_TITLE
    return {
        "title": title,
        "start_at": start_at,
        "end_at": start_at + DEFAULT_EVENT_DURATION,
    }


def parse_day_range(
    text: str, now: float, tz_name: str = DEFAULT_TZ
) -> tuple[float, float] | None:
    """Return local [00:00, next 00:00) bounds for today/tomorrow phrases."""
    if not text:
        return None
    words = _mask(str(text)).split()
    offset = None
    for word in ("послезавтра", "сегодня", "завтра"):
        if word in words:
            offset = _DAY_OFFSETS[word]
            break
    if offset is None:
        return None

    local_now = _localize(now, tz_name)
    tz = local_now.tzinfo
    start_day = local_now.date() + timedelta(days=offset)
    end_day = start_day + timedelta(days=1)
    start = datetime(start_day.year, start_day.month, start_day.day, tzinfo=tz)
    end = datetime(end_day.year, end_day.month, end_day.day, tzinfo=tz)
    return start.timestamp(), end.timestamp()
