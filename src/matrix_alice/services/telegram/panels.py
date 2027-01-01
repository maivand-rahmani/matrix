"""The screens of the bot: one message each, with buttons that change it in place.

A panel is ordinary Telegram text and an inline keyboard, so it works in every
client. Each one is built in the language of the chat.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from ...core.preferences.model import timezone_from_name
from ...integrations.weather.open_meteo import summary as weather_summary
from ...core.telegram.formatting import clip, escape_html
from ...core.telegram.models import TelegramContext, TelegramReply
from ...observability import log
from .texts import tr

# What each speaker button says to Alice.
SPEAKER_COMMANDS = {
    "prev": "предыдущий трек",
    "pause": "пауза",
    "resume": "продолжи",
    "next": "следующий трек",
    "down": "тише",
    "up": "громче",
    "stop": "стоп",
    "wave": "включи мою волну",
    "calm": "включи спокойную музыку",
    "upbeat": "включи бодрую музыку",
}
VOICE_MODES = ("off", "auto", "on")

_WEEKDAYS = {
    "ru": ("пн", "вт", "ср", "чт", "пт", "сб", "вс"),
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
}
_MONTHS = {
    "ru": (
        "января", "февраля", "марта", "апреля", "мая", "июня", "июля",
        "августа", "сентября", "октября", "ноября", "декабря",
    ),
    "en": (
        "January", "February", "March", "April", "May", "June", "July",
        "August", "September", "October", "November", "December",
    ),
}


def speaker_rows(language: str) -> list:
    """The remote control shown under anything that touched the speaker."""

    def key(action: str):
        return (tr(language, f"spk_{action}"), f"spk:{action}")

    # Two or three a row: a phone cuts four labels short.
    return [
        [key("prev"), key("next")],
        [key("pause"), key("resume")],
        [key("down"), key("up"), key("stop")],
    ]


def back_row(language: str, refresh: str = "") -> list:
    row = [(tr(language, "menu"), "p:home")]
    if refresh:
        row.append((tr(language, "refresh"), f"p:{refresh}"))
    return row


def home_rows(language: str) -> list:
    def open_panel(label: str, panel: str):
        return (tr(language, label), f"p:{panel}")

    return [
        [open_panel("weather_button", "weather")],
        [open_panel("speaker_button", "speaker"), open_panel("today_button", "today")],
        [open_panel("todos_button", "todos"), open_panel("reminders_button", "reminders")],
        [open_panel("work_button", "work"), open_panel("server_button", "server")],
        [open_panel("memory_button", "memory"), open_panel("watch_button", "watch")],
        [open_panel("settings_button", "settings")],
    ]


# The bottom keyboard: label key -> screen it opens.
KEYBOARD = (
    (("keyboard_menu", "home"), ("speaker_button", "speaker"), ("today_button", "today")),
    (("todos_button", "todos"), ("work_button", "work"), ("settings_button", "settings")),
)
STYLES = ("short", "normal", "detailed")


def keyboard_rows(language: str) -> list:
    return [[tr(language, key) for key, _panel in row] for row in KEYBOARD]


def keyboard_panel(text: str) -> str:
    """The screen a bottom-keyboard press asks for, "" for ordinary text."""
    wanted = str(text or "").strip()
    for row in KEYBOARD:
        for key, panel in row:
            if wanted in (tr("ru", key), tr("en", key)):
                return panel
    return ""


def speaker_rejects(settings) -> bool:
    """The webhook has no skill id and no allowlist, so every request gets 403."""
    return bool(
        getattr(settings, "webhook_verify_skill_id", False)
        and not getattr(settings, "webhook_skill_id", "")
        and not str(getattr(settings, "webhook_user_allowlist", "") or "").strip()
    )


def _section(title: str, lines: list) -> list:
    """A headed block; the quote bar sets it apart from the next one."""
    body = "\n".join(lines)
    head = ["", f"<b>{title}</b>"] if title else [""]
    return [*head, f"<blockquote>{body}</blockquote>"]


def _bar(percent) -> str:
    filled = max(0, min(10, round(float(percent) / 10)))
    return "▰" * filled + "▱" * (10 - filled)


def _page(title: str, lines: list, rows: list) -> TelegramReply:
    text = f"<b>{escape_html(title)}</b>"
    body = "\n".join(lines).strip()
    if body:
        text += "\n" + body
    return TelegramReply(text=text, parse_mode="HTML", buttons=rows)


def _day(moment: datetime, language: str) -> str:
    return (
        f"{_WEEKDAYS[language][moment.weekday()]}, {moment.day} "
        f"{_MONTHS[language][moment.month - 1]}"
    )


class Panels:
    """Builds every screen from the services the router already holds."""

    def __init__(self, router):
        self.router = router

    PANELS = (
        "home",
        "weather",
        "speaker",
        "today",
        "todos",
        "reminders",
        "work",
        "server",
        "memory",
        "watch",
        "settings",
        "style",
    )

    def render(self, name: str, ctx: TelegramContext, language: str) -> TelegramReply:
        if name not in self.PANELS:
            name = "home"
        return getattr(self, name)(ctx, language)

    # -- helpers ---------------------------------------------------------

    def _zone(self, ctx):
        return timezone_from_name(self.router._tz_name(ctx))

    def _now(self, ctx) -> datetime:
        return datetime.fromtimestamp(float(self.router._now()), self._zone(ctx))

    def _when(self, reminder: dict, ctx, language: str) -> str:
        """"today 18:00", "every day at 09:00", "Mon, 5 January 10:00"."""
        kind = str(reminder.get("kind") or "once")
        hour = str(reminder.get("time_of_day") or "")
        if kind == "daily":
            return f"{'каждый день' if language == 'ru' else 'every day'} {hour}".strip()
        if kind == "weekdays":
            return f"{'по будням' if language == 'ru' else 'weekdays'} {hour}".strip()
        try:
            at = datetime.fromtimestamp(float(reminder.get("next_run_at")), self._zone(ctx))
        except (TypeError, ValueError, OverflowError, OSError):
            return ""
        if kind == "weekly":
            every = "по " if language == "ru" else "every "
            return f"{every}{_WEEKDAYS[language][at.weekday()]} {at:%H:%M}"
        today = self._now(ctx).date()
        if at.date() == today:
            return f"{'сегодня' if language == 'ru' else 'today'} {at:%H:%M}"
        if at.date() == today + timedelta(days=1):
            return f"{'завтра' if language == 'ru' else 'tomorrow'} {at:%H:%M}"
        return f"{_day(at, language)} {at:%H:%M}"

    def _rows_of(self, method: str, *args) -> list:
        store = self.router.personal_store
        if store is None:
            return []
        try:
            return list(getattr(store, method)(*args) or [])
        except Exception as exc:
            log("telegram panel read failed", method, type(exc).__name__)
            return []

    def _due_today(self, ctx, uid: str) -> list:
        now = self._now(ctx)
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
        due = [
            item
            for item in self._rows_of("list_reminders", uid)
            if item.get("enabled", True)
            and start.timestamp() <= float(item.get("next_run_at") or 0) < end.timestamp()
        ]
        return sorted(due, key=lambda item: float(item.get("next_run_at") or 0))

    # -- screens ---------------------------------------------------------

    def home(self, ctx, language: str) -> TelegramReply:
        name = getattr(self.router.settings, "assistant_name", "") or "Matrix Alice"
        facts = []
        uid = self.router._uid(ctx)
        todos = self._rows_of("list_todos", uid)
        if todos:
            facts.append(tr(language, "home_todos", count=len(todos)))
        due = self._due_today(ctx, uid)
        if due:
            facts.append(tr(language, "home_reminders", count=len(due)))
        running = [1 for _job, active in self._jobs(ctx.user_key) if active]
        if running:
            facts.append(tr(language, "home_running", count=len(running)))
        failed = self.router._failed_jobs(ctx)
        if failed:
            facts.append(tr(language, "home_failed", count=len(failed)))
        if self.router._may_use_assistant(ctx):
            if speaker_rejects(self.router.settings):
                facts.append(escape_html(tr(language, "alice_rejected")))
            else:
                ready = self.router._speaker_ready()
                facts.append(tr(language, "home_speaker_on" if ready else "home_speaker_off"))
        lines = _section("", facts) if facts else []
        lines += ["", tr(language, "home_intro")]
        rows = home_rows(language)
        rows[-1].append((tr(language, "help_button"), "help:all"))
        if self.router.manages(ctx):
            rows.append([(tr(language, "goals_button"), "mx:goals"),
                         (tr(language, "matrix_button"), "mx:status")])
        widgets = self.router.widgets
        if widgets.available(ctx) and not widgets.enabled(ctx):
            # Say why there are no cards here, and offer them back.
            lines += ["", tr(language, "w_off_here")]
            rows.append([(tr(language, "w_widgets_on"), "set:widgets:on")])
        return _page(name, lines, rows)

    def speaker(self, ctx, language: str) -> TelegramReply:
        if not self.router._speaker_ready():
            return _page(
                tr(language, "speaker_title"),
                [escape_html(tr(language, "speaker_off"))],
                [back_row(language)],
            )
        presets = [
            (tr(language, f"spk_{action}"), f"spk:{action}")
            for action in ("wave", "calm", "upbeat")
        ]
        return _page(
            tr(language, "speaker_title"),
            [tr(language, "speaker_note")],
            [*speaker_rows(language), presets, back_row(language)],
        )

    def today(self, ctx, language: str) -> TelegramReply:
        now = self._now(ctx)
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
        uid = self.router._uid(ctx)
        lines: list[str] = []

        events, calendar_failed = self._events(uid, start, end, language)
        if events:
            lines += _section(tr(language, "today_events"), events)
        if calendar_failed:
            lines += ["", tr(language, "calendar_failed")]

        due = self._due_today(ctx, uid)
        if due:
            found = []
            for item in due[:6]:
                at = datetime.fromtimestamp(float(item["next_run_at"]), start.tzinfo)
                found.append(f"• {at:%H:%M} {escape_html(clip(item.get('text'), 80))}")
            lines += _section(tr(language, "today_reminders"), found)

        todos = self._rows_of("list_todos", uid)
        if todos:
            lines += _section(
                tr(language, "today_todos"),
                [f"• {escape_html(clip(item.get('text'), 80))}" for item in todos[:6]],
            )

        if not lines:
            lines = [tr(language, "today_empty")]
        title = f"{tr(language, 'today_title')}, {_day(now, language)}"
        rows = [
            [
                (tr(language, "todos_button"), "p:todos"),
                (tr(language, "reminders_button"), "p:reminders"),
            ],
            back_row(language, "today"),
        ]
        return _page(title, lines, rows)

    def _event_rows(self, uid: str, start: datetime, end: datetime, language: str):
        """``(time, title)`` for today's events and whether the calendar failed."""
        calendar = self.router.calendar
        found: list[tuple[str, str]] = []
        failed = False
        if calendar is not None and getattr(calendar, "available", False):
            try:
                for event in calendar.events(start, end):
                    at = (
                        tr(language, "all_day")
                        if event.all_day
                        else f"{event.start.astimezone(start.tzinfo):%H:%M}"
                    )
                    found.append((at, event.title))
            except Exception as exc:
                log("telegram panel calendar failed", type(exc).__name__)
                failed = True
        for event in self._rows_of(
            "list_events", uid, start.timestamp(), end.timestamp()
        ):
            at = datetime.fromtimestamp(float(event.get("start_at") or 0), start.tzinfo)
            found.append((f"{at:%H:%M}", event.get("title")))
        return found[:8], failed

    def _events(self, uid: str, start: datetime, end: datetime, language: str):
        found, failed = self._event_rows(uid, start, end, language)
        lines = [f"• {at} {escape_html(clip(title, 80))}" for at, title in found]
        return lines, failed

    def weather(self, ctx, language: str) -> TelegramReply:
        client, city = self.router.weather, self.router._city(ctx)
        found = client.forecast(city, language) if client is not None and city else None
        if found is None:
            note = tr(language, "w_weather_off" if city else "w_no_city")
        else:
            note = weather_summary(found, language)
        title = tr(language, "w_title_weather")
        return _page(title, [escape_html(note)], [back_row(language, "weather")])

    def todos(self, ctx, language: str) -> TelegramReply:
        if self.router.personal_store is None:
            return _page(
                tr(language, "todos_title"),
                [tr(language, "todos_unavailable")],
                [back_row(language)],
            )
        todos = self._rows_of("list_todos", self.router._uid(ctx))
        if not todos:
            return _page(
                tr(language, "todos_title"),
                [tr(language, "todos_empty")],
                [back_row(language, "todos")],
            )
        lines, rows = [], []
        for todo in todos[:15]:
            number = todo.get("id")
            lines.append(
                f"▫️ <code>#{number}</code> {escape_html(clip(todo.get('text'), 140))}"
            )
            if len(rows) < 6:
                rows.append(
                    [
                        (f"✅ #{number}", self.router._action("task_done", {"id": number}, ctx)),
                        (f"🗑 #{number}", self.router._action("task_delete", {"id": number}, ctx)),
                    ]
                )
        lines = [*_section("", lines), "", tr(language, "todos_hint")]
        rows.append(back_row(language, "todos"))
        return _page(tr(language, "todos_title"), lines, rows)

    def reminders(self, ctx, language: str) -> TelegramReply:
        title = tr(language, "reminders_title")
        if self.router.personal_store is None:
            return _page(
                title, [tr(language, "reminders_unavailable")], [back_row(language)]
            )
        reminders = self._rows_of("list_reminders", self.router._uid(ctx))
        if not reminders:
            return _page(
                title,
                [tr(language, "reminders_empty")],
                [back_row(language, "reminders")],
            )
        lines, rows = [], []
        for item in reminders[:15]:
            number = item.get("id")
            lines.append(
                f"🔔 <code>#{number}</code> {escape_html(self._when(item, ctx, language))}"
                f": {escape_html(clip(item.get('text'), 120))}"
            )
            if len(rows) < 5:
                snooze = self.router._action(
                    "reminder_snooze", {"id": number, "minutes": 60}, ctx
                )
                delete = self.router._action("reminder_delete", {"id": number}, ctx)
                rows.append(
                    [
                        (f"{tr(language, 'snooze')} #{number}", snooze),
                        (f"🗑 #{number}", delete),
                    ]
                )
        lines = [*_section("", lines), "", tr(language, "reminders_hint")]
        rows.append(back_row(language, "reminders"))
        return _page(title, lines, rows)

    def work(self, ctx, language: str) -> TelegramReply:
        lines: list[str] = []
        monitor = self.router.monitor
        active, recent, offline = [], [], False
        if monitor is not None:
            try:
                active, recent, _ids = monitor.snapshot()
            except Exception as exc:
                log("telegram panel sessions failed", type(exc).__name__)
                offline = True

        def session_line(session: dict) -> str:
            title = session.get("title") or tr(language, "untitled")
            return f"• {escape_html(clip(title, 70))}"

        if active:
            lines += ["", f"<b>{tr(language, 'work_running')}</b>"]
            lines += [session_line(item) for item in active[:5]]

        failed = self.router._failed_jobs(ctx, limit=5)
        if failed:
            lines += ["", f"<b>{tr(language, 'work_failed')}</b>"]
            for job in failed:
                command = job.get("command") or tr(language, "task")
                lines.append(
                    f"⚠️ <code>#{job.get('id')}</code> {escape_html(clip(command, 70))}"
                )
        jobs = self._jobs(ctx.user_key)
        if failed:
            shown = {job.get("id") for job in failed}
            jobs = [(job, running) for job, running in jobs if job.get("id") not in shown]
        jobs = [(job, running) for job, running in jobs if job.get("status") != "dismissed"]
        if jobs:
            lines += ["", f"<b>{tr(language, 'work_tasks')}</b>"]
            for job, running in jobs:
                mark = "⏳" if running else _job_mark(job.get("status"))
                command = job.get("command") or tr(language, "task")
                lines.append(
                    f"{mark} <code>#{job.get('id')}</code> {escape_html(clip(command, 70))}"
                )

        if not active and not any(running for _, running in jobs):
            lines = [tr(language, "work_none"), *lines]
        if offline:
            lines += ["", tr(language, "work_offline")]
        if recent:
            lines += ["", f"<b>{tr(language, 'work_recent')}</b>"]
            lines += [session_line(item) for item in recent[:3]]
        rows = [
            [
                (
                    f"{tr(language, 'result_button')} #{job.get('id')}",
                    self.router._action("jobs_result", {"id": str(job.get("id"))}, ctx),
                )
            ]
            for job, running in jobs
            if not running and job.get("status") == "done"
        ][:3]
        for job in failed[:3]:
            number = job.get("id")
            rows.append(
                [
                    (f"🔁 #{number}", f"job:retry:{number}"),
                    (f"ℹ️ #{number}", f"job:show:{number}"),
                    (f"✖️ #{number}", f"job:drop:{number}:w"),
                ]
            )
        if len(failed) > 1:
            rows.append([(tr(language, "job_drop_all"), "job:dropall:w")])
        if active:
            rows.append([(tr(language, "stop_sessions"), "sessions:stop_all")])
        rows.append(back_row(language, "work"))
        return _page(tr(language, "work_title"), lines, rows)

    def _jobs(self, user_id: str) -> list:
        """``(job, is_running)`` for what is running and what just finished."""
        service = self.router.jobs
        if service is None:
            return []
        try:
            running = list(service.active(user_id) or [])
            finished = list(service.recent(user_id, limit=5) or [])
        except Exception as exc:
            log("telegram panel jobs failed", type(exc).__name__)
            return []
        seen = {str(job.get("id")) for job in running}
        return [(job, True) for job in running[:5]] + [
            (job, False) for job in finished if str(job.get("id")) not in seen
        ][:4]

    def server(self, ctx, language: str) -> TelegramReply:
        health = self.router._health_snapshot() or {}
        lines: list[str] = []
        attention = False

        def add(label: str, value, suffix: str = "", bad: bool = False):
            nonlocal attention
            if value is None:
                return
            attention = attention or bad
            mark = " ⚠️" if bad else ""
            gauge = f"{_bar(value)} " if suffix == "%" else ""
            lines.append(
                f"{tr(language, label)}: {gauge}<b>{escape_html(value)}{suffix}</b>{mark}"
            )

        disk = health.get("disk_percent")
        memory = health.get("mem_percent")
        failed = health.get("failed_units")
        cert = health.get("cert_days_left")
        uptime = health.get("uptime_sec")
        add("server_disk", disk, "%", bool(disk is not None and disk >= 85))
        add("server_memory", memory, "%", bool(memory is not None and memory >= 90))
        load = health.get("load_1m")
        add("server_load", f"{load:.2f}" if load is not None else None)
        add("server_uptime", _duration(uptime, language) if uptime is not None else None)
        add("server_failed", failed, "", bool(failed))
        add("server_cert", cert, "", bool(cert is not None and cert < 14))
        if lines:
            lines = [
                tr(language, "server_attention" if attention else "server_ok"),
                *_section("", lines),
            ]
        else:
            lines = [tr(language, "server_no_data")]
        if speaker_rejects(self.router.settings):
            lines += ["", escape_html(tr(language, "alice_rejected"))]
        rows = []
        if str(ctx.role or "") in ("admin", "owner"):
            rows.append([(tr(language, "logs_button"), "cmd:logs matrix 40")])
        rows.append(back_row(language, "server"))
        return _page(tr(language, "server_title"), lines, rows)

    def memory(self, ctx, language: str) -> TelegramReply:
        title = tr(language, "memory_title")
        store = self.router.memory_store
        if store is None:
            return _page(title, [tr(language, "memory_off")], [back_row(language)])
        try:
            facts = store.list_facts(self.router._uid(ctx), limit=20) or []
        except Exception as exc:
            log("telegram panel memory failed", type(exc).__name__)
            return _page(title, [tr(language, "memory_off")], [back_row(language)])
        if facts:
            lines = _section(
                "", [f"• {escape_html(clip(fact.get('content'), 140))}" for fact in facts]
            )
            lines += ["", tr(language, "memory_hint")]
        else:
            lines = [tr(language, "memory_empty")]
        return _page(title, lines, [back_row(language, "memory")])

    def watch(self, ctx, language: str) -> TelegramReply:
        title = tr(language, "watch_title")
        watch = self.router._watch()
        status = watch.status(language) if watch is not None else {"enabled": False}
        if not status["enabled"]:
            return _page(title, [tr(language, "watch_disabled")], [back_row(language)])
        settings = self.router.settings
        paused = status["paused"]
        lines = [
            tr(language, "watch_paused")
            if paused
            else tr(language, "watch_on", minutes=settings.brain_watch_interval_min),
            "",
        ]
        things = ", ".join(status["watching"])
        if status["instructions"]:
            things = f"{things} {tr(language, 'watch_instructions')}".strip()
        if things:
            lines.append(escape_html(tr(language, "watch_watching", things=things)))
        if settings.brain_watch_quiet:
            lines.append(
                escape_html(tr(language, "watch_quiet", hours=settings.brain_watch_quiet))
            )
        if status["last_at"] is not None:
            lines.append(
                tr(language, "watch_last", time=f"{status['last_at']:%d.%m %H:%M}")
            )
        if not status["model_ok"]:
            lines.append(tr(language, "watch_model_failed"))
        lines += [f"⚠️ {escape_html(problem)}" for problem in status["problems"]]
        switch = (
            (tr(language, "watch_resume"), "set:watch:on")
            if paused
            else (tr(language, "watch_pause"), "set:watch:off")
        )
        rows = [
            [(tr(language, "watch_now"), "set:watch:now"), switch],
            back_row(language, "watch"),
        ]
        return _page(title, lines, rows)

    def settings(self, ctx, language: str) -> TelegramReply:
        current = self.router._voice_mode(ctx)
        voice_ready = bool(getattr(self.router.voice, "tts_configured", False))
        label = tr(language, f"voice_{current}")
        lines = [
            tr(language, "settings_language"),
            tr(language, "settings_voice", mode=label.split(" ", 1)[-1].lower()),
        ]
        rows = []
        if voice_ready:
            rows += [
                [
                    (
                        ("• " if mode == current else "") + tr(language, f"voice_{mode}"),
                        f"set:voice:{mode}",
                    )
                ]
                for mode in VOICE_MODES
            ]
        else:
            lines.append(escape_html(tr(language, "settings_voice_off_server")))
        rows.append([(tr(language, "style_button"), "p:style")])
        if ctx.is_private:
            on = self.router._keyboard_on(ctx)
            rows.append(
                [
                    (
                        tr(language, "keyboard_off" if on else "keyboard_on"),
                        f"set:keyboard:{'off' if on else 'on'}",
                    )
                ]
            )
        rows.append([(tr(language, "new_chat"), "set:new")])
        if self.router.widgets.available(ctx):
            rows.append([(tr(language, "w_widgets_on"), "set:widgets:on")])
        rows.append(back_row(language))
        return _page(tr(language, "settings_title"), lines, rows)

    def style(self, ctx, language: str) -> TelegramReply:
        current = self.router._style(ctx)
        rows = [
            [
                (
                    ("• " if style == current else "") + tr(language, f"style_{style}"),
                    f"set:style:{style}",
                )
                for style in STYLES
            ],
            [(tr(language, "settings_button"), "p:settings"), *back_row(language)],
        ]
        label = tr(language, f"style_{current}").lower()
        return _page(
            tr(language, "style_title"), [tr(language, "style_now", style=label)], rows
        )


def _duration(seconds, language: str) -> str:
    """The two largest units: "3 d 4 h", "11 min"."""
    minutes = max(0, int(float(seconds))) // 60
    days, hours, minutes = minutes // 1440, minutes // 60 % 24, minutes % 60
    units = ("d", "h", "min") if language == "en" else ("дн", "ч", "мин")
    parts = [f"{value} {unit}" for value, unit in zip((days, hours, minutes), units) if value]
    return " ".join(parts[:2]) or f"0 {units[2]}"


def _job_mark(status) -> str:
    value = str(status or "")
    if value == "done":
        return "✅"
    if value == "cancelled":
        return "⏹"
    return "⚠️"
