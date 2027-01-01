"""Personal voice commands: reminders, todos, notes and local calendar."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from ...core.dialogue.commands import normalize_command
from ...core.dialogue.models import SpokenReply
from ...core.preferences import canonical_timezone_name, timezone_from_name
from ...core.planning.schedule import (
    DEFAULT_TZ,
    ParsedReminder,
    _localize,
    parse_day_range,
    parse_event,
    parse_reminder,
)

_MONTHS_GEN = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)

_WEEKDAY_FORMS = {
    0: "каждый понедельник",
    1: "каждый вторник",
    2: "каждую среду",
    3: "каждый четверг",
    4: "каждую пятницу",
    5: "каждую субботу",
    6: "каждое воскресенье",
}

_REMINDER_LIST_PHRASES = {
    "что у меня в напоминаниях",
    "мои напоминания",
    "список напоминаний",
    "что в напоминаниях",
    "какие у меня напоминания",
    "покажи напоминания",
    "напоминания",
}

_REMINDER_CLEAR_PHRASES = {
    "удали все напоминания",
    "очисти напоминания",
    "очисти все напоминания",
    "убери все напоминания",
    "удали напоминания",
    "удали все мои напоминания",
}

_REMINDER_CANCEL_PREFIXES = (
    "удали напоминание ",
    "отмени напоминание ",
    "убери напоминание ",
)

_TODO_LIST_PHRASES = {
    "что в списке",
    "что у меня в списке",
    "покажи список",
    "покажи список дел",
    "список дел",
    "мои задачи",
    "что в списке дел",
    "что у меня в списке дел",
}

_TODO_CLEAR_PHRASES = {
    "очисти список",
    "очисти список дел",
    "очисти мои задачи",
    "убери все из списка",
}

_NOTES_LIST_PHRASES = {
    "покажи заметки",
    "мои заметки",
    "список заметок",
    "что в заметках",
}

_CALENDAR_PHRASES = {
    "что в календаре",
    "что у меня в календаре",
    "календарь",
    "что у меня сегодня",
    "что у меня на сегодня",
    "планы на сегодня",
    "что у меня завтра",
    "что у меня на завтра",
    "планы на завтра",
    "что у меня на неделю",
    "что у меня на неделе",
    "что у меня на этой неделе",
    "планы на неделю",
    "планы на неделе",
}

_WEEKDAY_PLURALS = {
    "будням",
    "выходным",
    "понедельникам",
    "вторникам",
    "средам",
    "четвергам",
    "пятницам",
    "субботам",
    "воскресеньям",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    mod10 = n % 10
    mod100 = n % 100
    if mod10 == 1 and mod100 != 11:
        return one
    if 2 <= mod10 <= 4 and not (12 <= mod100 <= 14):
        return few
    return many


def _strip_prefix(raw: str, prefix: str) -> str | None:
    """Return text after a case-insensitive ё-normalized prefix, or None."""
    low = raw.lower().replace("ё", "е")
    if low.startswith(prefix):
        return raw[len(prefix):].strip(" \t,.;:!?—-–")
    return None


def _human_delta(seconds: float) -> str:
    secs = int(round(seconds))
    if secs <= 0:
        return "через несколько секунд"
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days} {_plural(days, 'день', 'дня', 'дней')}")
    if hours:
        parts.append(f"{hours} {_plural(hours, 'час', 'часа', 'часов')}")
    if minutes:
        parts.append(f"{minutes} {_plural(minutes, 'минута', 'минуты', 'минут')}")
    if not parts:
        return "через несколько секунд"
    return "через " + " ".join(parts)


def _format_date_time(ts: float, now: float, tz_name: str) -> str:
    local_run = _localize(ts, tz_name)
    local_now = _localize(now, tz_name)
    diff = (local_run.date() - local_now.date()).days
    hm = local_run.strftime("%H:%M")
    if diff == 0:
        return f"сегодня в {hm}"
    if diff == 1:
        return f"завтра в {hm}"
    if diff == -1:
        return f"вчера в {hm}"
    month = _MONTHS_GEN[local_run.month - 1]
    year = "" if local_run.year == local_now.year else f" {local_run.year}"
    return f"{local_run.day} {month}{year} в {hm}"


def _format_recurring(kind: str, time_of_day: str, weekdays) -> str:
    hm = time_of_day or "09:00"
    days = list(weekdays or ())
    if kind == "weekdays":
        if days == [0, 1, 2, 3, 4]:
            return f"по будням в {hm}"
        if days == [5, 6]:
            return f"по выходным в {hm}"
    if kind in ("weekly", "weekdays") and days:
        form = _WEEKDAY_FORMS.get(int(days[0]))
        if form:
            return f"{form} в {hm}"
    return f"каждый день в {hm}"


def _format_reminder_when(rem: dict, now: float, tz_name: str) -> str:
    kind = str(rem.get("kind") or "once")
    if kind in ("daily", "weekly", "weekdays"):
        return _format_recurring(
            kind, rem.get("time_of_day") or "", rem.get("weekdays") or ()
        )
    return _format_date_time(rem.get("next_run_at", now), now, tz_name)


def _looks_like_reminder(tokens) -> bool:
    if not tokens:
        return False
    first = tokens[0]
    if first.startswith("напомн") or first.startswith("напомин"):
        return True
    if first in ("каждое", "каждый", "каждую"):
        return True
    if first == "по" and len(tokens) > 1 and tokens[1] in _WEEKDAY_PLURALS:
        return True
    return False


def _day_bounds(now: float, tz_name: str, offset: int = 0):
    local_now = _localize(now, tz_name)
    tz = local_now.tzinfo
    start_day = local_now.date() + timedelta(days=offset)
    end_day = start_day + timedelta(days=1)
    start = datetime(start_day.year, start_day.month, start_day.day, tzinfo=tz)
    end = datetime(end_day.year, end_day.month, end_day.day, tzinfo=tz)
    return start.timestamp(), end.timestamp()


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class PersonalService:
    """Voice-facing personal data commands backed by PersonalStore."""

    def __init__(
        self,
        store,
        settings,
        now_fn=None,
        preferences=None,
        identity=None,
    ):
        self.store = store
        self.settings = settings
        self._now_fn = now_fn or time.time
        self.preferences = preferences
        self.identity = identity

    def now(self) -> float:
        return float(self._now_fn())

    @property
    def tz_name(self) -> str:
        return getattr(self.settings, "user_timezone", DEFAULT_TZ) or DEFAULT_TZ

    def _uid(self, user_id):
        if not user_id:
            return user_id
        identity = self.identity
        if identity is None:
            return user_id
        for name in ("resolve", "resolve_canonical_id", "canonical_user_id"):
            resolver = getattr(identity, name, None)
            if callable(resolver):
                try:
                    resolved = resolver(user_id)
                except Exception:
                    return user_id
                return str(resolved or user_id)
        return user_id

    def _preferences_timezone_name(self, user_id) -> str:
        prefs = self.preferences
        if prefs is None or not user_id:
            return ""
        for method_name in ("resolve_timezone_name", "timezone_name"):
            method = getattr(prefs, method_name, None)
            if callable(method):
                try:
                    name = method(user_id, fallback=self.tz_name)
                except TypeError:
                    try:
                        name = method(user_id)
                    except Exception:
                        name = ""
                except Exception:
                    name = ""
                canonical = canonical_timezone_name(name) if name else None
                if canonical:
                    return canonical
        getter = getattr(prefs, "get", None)
        if callable(getter):
            try:
                value = getter(user_id)
            except Exception:
                value = None
            raw = getattr(value, "timezone", "")
            if not raw and isinstance(value, dict):
                raw = value.get("timezone", "")
            canonical = canonical_timezone_name(raw) if raw else None
            if canonical:
                return canonical
        return ""

    def tz_name_for(self, user_id) -> str:
        name = self._preferences_timezone_name(user_id)
        if name:
            return name
        canonical = canonical_timezone_name(self.tz_name)
        return canonical or DEFAULT_TZ

    def resolve_timezone(self, user_id, fallback=None):
        name = self._preferences_timezone_name(user_id)
        if name:
            tz = timezone_from_name(name)
            if tz is not None:
                return tz
        if fallback is not None:
            if isinstance(fallback, str):
                tz = timezone_from_name(fallback)
                if tz is not None:
                    return tz
            elif hasattr(fallback, "utcoffset"):
                return fallback
        return (
            timezone_from_name(self.tz_name_for(user_id))
            or timezone_from_name(DEFAULT_TZ)
            or timezone.utc
        )

    # -- named-session helpers used by the conversation layer -----------

    def save_named_session(self, user_id: str, name: str, session_id: str) -> None:
        self.store.save_named_session(self._uid(user_id), name, session_id)

    def find_named_session(self, user_id: str, name: str):
        return self.store.get_named_session(self._uid(user_id), name)

    def list_named_sessions(self, user_id: str):
        return self.store.list_named_sessions(self._uid(user_id))

    # -- command entry point --------------------------------------------

    def handle(self, raw_command: str, user_id: str) -> SpokenReply | None:
        raw = (raw_command or "").strip()
        if not raw:
            return None
        norm = normalize_command(raw)
        if not norm:
            return None
        tokens = norm.split()

        # "запомни ..." belongs to long-term memory, not personal data.
        if tokens[0].startswith("запомн"):
            return None
        # Background agent tasks ("добавь в фоне ...") are not todo items.
        if "в фоне" in norm:
            return None
        user_id = self._uid(user_id)
        now = self.now()
        tz = self.tz_name_for(user_id)

        # ---- calendar listing -----------------------------------------
        if norm in _CALENDAR_PHRASES:
            return self._calendar_list_reply(user_id, norm, raw, now, tz)

        # ---- reminders: list / clear / cancel -------------------------
        if norm in _REMINDER_LIST_PHRASES:
            return self._reminder_list_reply(user_id, now, tz)
        if norm in _REMINDER_CLEAR_PHRASES:
            count = self.store.clear_reminders(user_id)
            if count:
                return SpokenReply("Хорошо, удалил все напоминания.")
            return SpokenReply("Напоминаний и так нет.")
        for prefix in _REMINDER_CANCEL_PREFIXES:
            tail = _strip_prefix(raw, prefix)
            if tail is not None:
                return self._cancel_reminder_reply(user_id, tail, now, tz)
        if norm in (
            "удали напоминание",
            "отмени напоминание",
            "убери напоминание",
        ):
            return SpokenReply(
                "Какое напоминание удалить? Назови номер или текст."
            )

        # ---- todos: list / clear --------------------------------------
        if norm in _TODO_LIST_PHRASES:
            return self._todo_list_reply(user_id)
        if norm in _TODO_CLEAR_PHRASES:
            count = self.store.clear_todos(user_id, include_done=True)
            if count:
                return SpokenReply("Хорошо, очистил список дел.")
            return SpokenReply("Список дел и так пуст.")

        # ---- notes: add / list ----------------------------------------
        for prefix in ("запиши заметку ", "новая заметка ", "сохрани заметку "):
            tail = _strip_prefix(raw, prefix)
            if tail:
                self.store.add_note(user_id, tail)
                return SpokenReply(f"Записал заметку: {tail}.")
        if norm in _NOTES_LIST_PHRASES:
            return self._notes_list_reply(user_id)

        # ---- todos: add / complete / remove ---------------------------
        for prefix in (
            "добавь в список дел ",
            "добавь в список ",
            "добавь задачу ",
        ):
            tail = _strip_prefix(raw, prefix)
            if tail:
                self.store.add_todo(user_id, tail)
                return SpokenReply(f"Добавил в список: {tail}.")

        for prefix in ("выполнено ", "сделано "):
            tail = _strip_prefix(raw, prefix)
            if tail:
                count = self.store.complete_todo(user_id, tail)
                if count:
                    return SpokenReply(f"Отметил как выполнено: {tail}.")
                return SpokenReply(f"Не нашёл в списке: {tail}.")

        for prefix in ("убери из списка ", "удали из списка "):
            tail = _strip_prefix(raw, prefix)
            if tail:
                count = self.store.remove_todo(user_id, tail)
                if count:
                    return SpokenReply(f"Убрал из списка: {tail}.")
                return SpokenReply(f"Не нашёл в списке: {tail}.")

        # ---- calendar: add event --------------------------------------
        event = parse_event(raw, now, tz)
        if event is not None:
            self.store.add_event(
                user_id,
                event["title"],
                event["start_at"],
                event.get("end_at"),
            )
            when = _format_date_time(event["start_at"], now, tz)
            return SpokenReply(
                f"Хорошо, добавил в календарь: {event['title']}, {when}."
            )

        # ---- reminders: add -------------------------------------------
        if _looks_like_reminder(tokens):
            parsed = parse_reminder(raw, now, tz)
            if parsed is None:
                return None
            return self._add_reminder_reply(user_id, parsed, norm, now, tz)

        return None

    # -- reminder handlers ----------------------------------------------

    def _add_reminder_reply(
        self,
        user_id: str,
        parsed: ParsedReminder,
        norm: str,
        now: float,
        tz: str,
    ) -> SpokenReply:
        self.store.add_reminder(
            user_id,
            parsed.text,
            parsed.kind,
            parsed.run_at,
            time_of_day=parsed.time_of_day,
            weekdays=parsed.weekdays,
            action_kind=parsed.action_kind,
        )
        recurring = parsed.kind in ("daily", "weekly", "weekdays")
        if recurring:
            when = _format_recurring(
                parsed.kind, parsed.time_of_day, parsed.weekdays
            )
        else:
            if "через" in norm.split():
                when = _human_delta(parsed.run_at - now)
            else:
                when = _format_date_time(parsed.run_at, now, tz)

        if parsed.action_kind == "digest":
            if recurring:
                text = f"Хорошо, буду присылать сводку {when}."
            else:
                text = f"Хорошо, пришлю сводку {when}."
        elif recurring:
            text = f"Хорошо, буду напоминать {when}: {parsed.text}."
        else:
            text = f"Хорошо, напомню {when}: {parsed.text}."
        return SpokenReply(text)

    def _cancel_reminder_reply(
        self, user_id: str, query: str, now: float, tz: str
    ) -> SpokenReply:
        q = query.strip()
        if not q:
            return SpokenReply(
                "Какое напоминание удалить? Назови номер или текст."
            )
        if q.isdigit():
            removed = self.store.remove_reminder(user_id, reminder_id=int(q))
        else:
            removed = self.store.remove_reminder(user_id, query=q)
        if removed:
            return SpokenReply("Хорошо, удалил напоминание.")
        reminders = self.store.list_reminders(user_id)
        if not reminders:
            return SpokenReply("Не нашёл такое напоминание. Напоминаний нет.")
        items = "; ".join(
            f"{rem['id']} — {rem['text']}" for rem in reminders[:5]
        )
        return SpokenReply(
            f"Не нашёл такое напоминание. Сейчас есть: {items}."
        )

    def _reminder_list_reply(self, user_id: str, now: float, tz: str) -> SpokenReply:
        reminders = self.store.list_reminders(user_id)
        if not reminders:
            return SpokenReply("Напоминаний нет.")
        count = len(reminders)
        word = _plural(count, "напоминание", "напоминания", "напоминаний")
        parts = [
            f"{rem['text']} — {_format_reminder_when(rem, now, tz)}"
            for rem in reminders[:2]
        ]
        if count == 1:
            tail = f"Ближайшее: {parts[0]}."
        else:
            tail = "Ближайшие: " + "; ".join(parts) + "."
        return SpokenReply(f"У тебя {count} {word}. {tail}")

    # -- todo handlers ---------------------------------------------------

    def _todo_list_reply(self, user_id: str) -> SpokenReply:
        todos = self.store.list_todos(user_id)
        if not todos:
            return SpokenReply("Список дел пуст.")
        count = len(todos)
        word = _plural(count, "задача", "задачи", "задач")
        items = [str(todo["text"]) for todo in todos[:5]]
        text = f"В списке {count} {word}: " + "; ".join(items)
        if count > 5:
            text += f" и ещё {count - 5}"
        return SpokenReply(text + ".")

    # -- notes handlers --------------------------------------------------

    def _notes_list_reply(self, user_id: str) -> SpokenReply:
        notes = self.store.list_notes(user_id, limit=10)
        if not notes:
            return SpokenReply("Заметок нет.")
        items = []
        for note in notes[:3]:
            text = str(note["text"]).strip()
            if len(text) > 80:
                text = text[:77].rstrip() + "..."
            items.append(text)
        return SpokenReply("Последние заметки: " + "; ".join(items) + ".")

    # -- calendar handlers ----------------------------------------------

    def _calendar_list_reply(
        self, user_id: str, norm: str, raw: str, now: float, tz: str
    ) -> SpokenReply:
        week = "неделю" in norm.split() or "неделе" in norm.split()
        if week:
            start_ts, _ = _day_bounds(now, tz, 0)
            end_ts, _ = _day_bounds(now, tz, 7)
            label = "неделю"
        else:
            bounds = parse_day_range(raw, now, tz)
            if bounds is None:
                bounds = _day_bounds(now, tz, 0)
                label = "сегодня"
            else:
                local_now = _localize(now, tz)
                local_start = _localize(bounds[0], tz)
                diff = (local_start.date() - local_now.date()).days
                label = {0: "сегодня", 1: "завтра", 2: "послезавтра"}.get(
                    diff, "этот день"
                )
            start_ts, end_ts = bounds

        events = self.store.list_events(user_id, start_ts, end_ts)
        if not events:
            return SpokenReply(f"На {label} событий нет.")
        parts = []
        for event in events[:4]:
            if week:
                local = _localize(event["start_at"], tz)
                month = _MONTHS_GEN[local.month - 1]
                when = f"{local.day} {month} в {local.strftime('%H:%M')}"
            else:
                local = _localize(event["start_at"], tz)
                when = f"в {local.strftime('%H:%M')}"
            parts.append(f"{when} — {event['title']}")
        count = len(events)
        if count == 1:
            head = f"На {label} одно событие: "
        else:
            word = _plural(count, "событие", "события", "событий")
            head = f"На {label} {count} {word}: "
        text = head + "; ".join(parts)
        if count > 4:
            text += f" и ещё {count - 4}"
        return SpokenReply(text + ".")
