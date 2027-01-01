"""Short Russian digest of personal plans for Telegram / morning brief."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from ...core.planning.schedule import DEFAULT_TZ, _localize
from ...core.preferences import canonical_timezone_name, timezone_from_name

_MAX_DIGEST_CHARS = 800

_PERIOD_GREETINGS = {
    "morning": "Доброе утро",
    "day": "Добрый день",
    "afternoon": "Добрый день",
    "evening": "Добрый вечер",
    "night": "Доброй ночи",
}

_WEEKDAYS = (
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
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


def _plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    mod10 = n % 10
    mod100 = n % 100
    if mod10 == 1 and mod100 != 11:
        return one
    if 2 <= mod10 <= 4 and not (12 <= mod100 <= 14):
        return few
    return many


def _format_number(value) -> str:
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, (int, float)):
        number = float(value)
        if number.is_integer():
            return str(int(number))
        return f"{number:.1f}"
    return str(value).strip()


def _health_entry(label: str, item) -> str:
    if item is None:
        return ""
    if isinstance(item, dict):
        for key in ("percent", "used_percent", "usage", "value", "pct"):
            if key in item and item[key] is not None:
                return _health_entry(label, item[key])
        return ""
    text = _format_number(item)
    if not text:
        return ""
    low = text.lower()
    if "%" in text or label in low:
        return text
    return f"{label} {text}%"


def format_health(value) -> str:
    """Normalize str / list / dict health payloads into one compact line."""
    if value is None:
        return ""
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, (list, tuple, set)):
        parts = [format_health(item) for item in value]
        return "; ".join(part for part in parts if part)
    if isinstance(value, dict):
        summary = value.get("summary")
        if summary:
            return " ".join(str(summary).split())
        parts = []
        for key, item in value.items():
            low = str(key).lower()
            label = None
            if "disk" in low or "диск" in low:
                label = "диск"
            elif "mem" in low or "ram" in low or "память" in low:
                label = "память"
            if label is None:
                continue
            entry = _health_entry(label, item)
            if entry:
                parts.append(entry)
        if parts:
            return ", ".join(parts)
        return ", ".join(
            f"{key}: {item}" for key, item in value.items() if item is not None
        )
    return str(value).strip()


def _day_bounds(local_now: datetime):
    tz = local_now.tzinfo
    start = datetime(local_now.year, local_now.month, local_now.day, tzinfo=tz)
    next_day = local_now.date() + timedelta(days=1)
    end = datetime(next_day.year, next_day.month, next_day.day, tzinfo=tz)
    return start.timestamp(), end.timestamp()


def _reminder_when(ts: float, local_now: datetime, tz: str) -> str:
    local_ts = _localize(ts, tz)
    diff = (local_ts.date() - local_now.date()).days
    hm = local_ts.strftime("%H:%M")
    if diff == 0:
        return f"в {hm}"
    if diff == 1:
        return f"завтра в {hm}"
    return f"{local_ts.day} {_MONTHS_GEN[local_ts.month - 1]} в {hm}"


class DigestService:
    """Builds a concise spoken/written digest from personal data."""

    def __init__(
        self,
        store,
        settings,
        health_provider=None,
        preferences=None,
        identity=None,
        work_monitor=None,
        jobs=None,
        alerts=None,
    ):
        self.store = store
        self.settings = settings
        self.health_provider = health_provider
        self.preferences = preferences
        self.identity = identity
        self.work_monitor = work_monitor
        self.jobs = jobs
        self.alerts = alerts

    def _sections(self) -> set[str]:
        raw = str(
            getattr(self.settings, "telegram_digest_sections", "") or ""
        )
        if not raw.strip():
            return {"server", "work", "jobs", "personal"}
        return {
            part.strip().lower()
            for part in raw.split(",")
            if part.strip()
        }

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

    def build(self, user_id: str, period: str = "morning", now=None) -> str:
        ts = time.time() if now is None else float(now)
        user_id = self._uid(user_id)
        tz = self.tz_name_for(user_id)
        local_now = _localize(ts, tz)

        greeting = _PERIOD_GREETINGS.get(
            str(period or "morning").lower(), "Здравствуйте"
        )
        sentences = [
            f"{greeting}! Сегодня {_WEEKDAYS[local_now.weekday()]}, "
            f"{local_now.day} {_MONTHS_GEN[local_now.month - 1]}."
        ]

        todos = self.store.list_todos(user_id)
        reminders = self.store.list_reminders(user_id)
        day_start, day_end = _day_bounds(local_now)
        events = self.store.list_events(user_id, day_start, day_end)

        has_plans = False

        if todos:
            has_plans = True
            items = [str(todo["text"]).strip() for todo in todos[:5]]
            line = "В списке дел: " + "; ".join(items)
            if len(todos) > 5:
                line += f" и ещё {len(todos) - 5}"
            sentences.append(line + ".")

        upcoming = [
            reminder
            for reminder in reminders
            if float(reminder.get("next_run_at", 0)) <= ts + 86400
        ]
        if upcoming:
            has_plans = True
            first = upcoming[0]
            when = _reminder_when(
                float(first.get("next_run_at", ts)), local_now, tz
            )
            if len(upcoming) == 1:
                sentences.append(
                    f"Напоминание: {first.get('text', '')} {when}."
                )
            else:
                word = _plural(
                    len(upcoming),
                    "напоминание",
                    "напоминания",
                    "напоминаний",
                )
                sentences.append(
                    f"Напоминаний на сутки: {len(upcoming)}, "
                    f"ближайшее — {first.get('text', '')} {when}."
                )

        if events:
            has_plans = True
            parts = []
            for event in events[:3]:
                local_event = _localize(float(event["start_at"]), tz)
                parts.append(
                    f"{local_event.strftime('%H:%M')} — {event.get('title', '')}"
                )
            line = "Сегодня в календаре: " + "; ".join(parts)
            if len(events) > 3:
                line += f" и ещё {len(events) - 3}"
            sentences.append(line + ".")

        if not has_plans:
            sentences.append("На сегодня особых планов и напоминаний нет.")

        sections = self._sections()
        period_low = str(period or "").lower()
        if "work" in sections and self.work_monitor is not None:
            try:
                active, recent, _ids = self.work_monitor.snapshot()
            except Exception:
                active, recent = [], []
            active = [item for item in (active or []) if isinstance(item, dict)]
            recent = [item for item in (recent or []) if isinstance(item, dict)]
            if active:
                titles = [
                    str(item.get("title") or "Задача").strip()[:60]
                    for item in active[:2]
                ]
                line = "В работе OpenCode: " + "; ".join(titles)
                if len(active) > 2:
                    line += f" и ещё {len(active) - 2}"
                sentences.append(line + ".")
            if period_low in ("evening", "night"):
                done = 0
                failed = 0
                for item in recent:
                    updated = item.get("time")
                    updated_ts = 0.0
                    if isinstance(updated, dict):
                        try:
                            updated_ts = float(
                                updated.get("updated")
                                or updated.get("created")
                                or 0
                            )
                        except (TypeError, ValueError):
                            updated_ts = 0.0
                    if updated_ts and not (day_start <= updated_ts < day_end):
                        continue
                    outcome = str(item.get("outcome") or "").lower()
                    if outcome == "succeeded":
                        done += 1
                    elif outcome == "failed":
                        failed += 1
                if done or failed:
                    sentences.append(
                        f"Завершено работ: {done}"
                        + (f", с ошибками: {failed}" if failed else "")
                        + "."
                    )

        if "jobs" in sections and self.jobs is not None:
            try:
                active_jobs = self.jobs.active(user_id) or []
            except Exception:
                active_jobs = []
            try:
                recent_jobs = self.jobs.recent(user_id, limit=30) or []
            except Exception:
                recent_jobs = []
            active_jobs = [j for j in active_jobs if isinstance(j, dict)]
            today_done = 0
            today_failed = 0
            for job in recent_jobs:
                if not isinstance(job, dict):
                    continue
                finished = job.get("finished_at") or job.get("updated_at")
                try:
                    finished_ts = float(finished or 0)
                except (TypeError, ValueError):
                    finished_ts = 0.0
                if not finished_ts or not (day_start <= finished_ts < day_end):
                    continue
                status = str(job.get("status") or "").lower()
                if status in ("done", "success", "succeeded", "ok"):
                    today_done += 1
                elif status in ("failed", "error"):
                    today_failed += 1
            if active_jobs:
                line = f"Фоновых задач в работе: {len(active_jobs)}"
                if today_done or today_failed:
                    line += (
                        f", за день выполнено {today_done}, с ошибками "
                        f"{today_failed}"
                    )
                sentences.append(line + ".")
            elif period_low in ("evening", "night") and (today_done or today_failed):
                sentences.append(
                    f"Фоновые задачи за день: выполнено {today_done}, "
                    f"с ошибками {today_failed}."
                )

        health_line = ""
        if "server" in sections and self.health_provider is not None:
            try:
                health_line = format_health(self.health_provider())
            except Exception:
                health_line = ""
        if health_line:
            sentences.append(f"Состояние сервера: {health_line.rstrip('.')}.")
        if "server" in sections and self.alerts is not None:
            try:
                status = self.alerts.status() or {}
                active_alerts = int(status.get("active_count") or 0)
            except Exception:
                active_alerts = 0
            if active_alerts > 0:
                sentences.append(f"Активных алертов: {active_alerts}.")

        text = " ".join(" ".join(sentences).split())
        if len(text) > _MAX_DIGEST_CHARS:
            text = text[: _MAX_DIGEST_CHARS - 3].rstrip() + "..."
        return text
