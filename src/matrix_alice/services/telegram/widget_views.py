"""What each screen shows as a widget: a small piece of state the page draws.

Keys, kept short because Telegram allows 1024 bytes: ``s`` screen, ``h`` header
``[theme, eyebrow, big, line, icon]``, ``t`` hours ``[time, icon, value]``,
``g`` gauges ``[label, percent, text]``, ``l`` lists ``[title, [[icon, text,
note, buttons]]]``, ``r`` button rows, ``k`` big buttons, ``p`` footnote,
``m`` short message. A button is ``[label, action, chosen]``.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from ...integrations.weather.open_meteo import describe
from ...observability import log
from .panels import STYLES, VOICE_MODES, _day, _duration, speaker_rejects
from .texts import tr

STATE_BYTES = 1024
SCREENS = (
    "home",
    "weather",
    "today",
    "todos",
    "reminders",
    "speaker",
    "work",
    "server",
    "memory",
    "watch",
    "settings",
)
_HOME_ROWS = (
    (("weather_button", "weather"), ("today_button", "today")),
    (("todos_button", "todos"), ("reminders_button", "reminders")),
    (("speaker_button", "speaker"), ("work_button", "work")),
    (("server_button", "server"), ("memory_button", "memory")),
    (("watch_button", "watch"), ("settings_button", "settings")),
)
_SPEAKER_KEYS = (
    (("⏮", "prev"), ("⏸", "pause"), ("▶️", "resume"), ("⏭", "next")),
    (("🔉", "down"), ("⏹", "stop"), ("🔊", "up")),
)
_PRESETS = ("wave", "calm", "upbeat")
_JOB_MARKS = {"done": "✅", "cancelled": "⏹"}


def short(value, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def encode(state: dict) -> str:
    return json.dumps(state, ensure_ascii=False, separators=(",", ":"))


def fit(state: dict, limit: int = STATE_BYTES) -> str:
    """The state as text, giving up the least important parts until it fits."""
    while len(encode(state).encode("utf-8")) > limit:
        sections = [items for _title, items in state.get("l", []) if len(items) > 1]
        if sections:
            max(sections, key=len).pop()
        elif state.get("t"):
            del state["t"]
        elif state.get("p"):
            del state["p"]
        elif state.get("l"):
            del state["l"]
        elif state.get("g"):
            del state["g"]
        else:
            state = {"s": state.get("s"), "v": state.get("v"), "p": "…"}
            break
    return encode(state)


class Views:
    """Builds widget states from the services the router already holds."""

    def __init__(self, router):
        self.router = router

    def build(self, screen: str, ctx, language: str) -> dict:
        if screen not in SCREENS:
            screen = "home"
        state = {"s": screen}
        state.update(getattr(self, screen)(ctx, language))
        return state

    # -- helpers ---------------------------------------------------------

    def _now(self, ctx) -> datetime:
        return self.router.panels._now(ctx)

    def _date(self, ctx, language: str) -> str:
        return _day(self._now(ctx), language)

    def _rows_of(self, method: str, *args) -> list:
        return self.router.panels._rows_of(method, *args)

    def forecast(self, ctx, language: str) -> dict | None:
        client = self.router.weather
        city = self.router._city(ctx)
        return client.forecast(city, language) if client is not None and city else None

    @staticmethod
    def _sky(code, night: bool) -> str:
        if night:
            return "night"
        if code in (0, 1):
            return "sky"
        if code in (71, 73, 75, 77, 85, 86):
            return "snow"
        return "cloud" if code in (2, 3, 45, 48) else "rain"

    # -- screens ---------------------------------------------------------

    def home(self, ctx, language: str) -> dict:
        router = self.router
        uid = router._uid(ctx)
        facts = []
        todos = self._rows_of("list_todos", uid)
        if todos:
            facts.append(tr(language, "home_todos", count=len(todos)))
        due = router.panels._due_today(ctx, uid)
        if due:
            facts.append(tr(language, "home_reminders", count=len(due)))
        failed = router._failed_jobs(ctx)
        if failed:
            facts.append(tr(language, "home_failed", count=len(failed)))
        name = getattr(router.settings, "assistant_name", "") or "Matrix Alice"
        rows = [
            [[tr(language, key), f"p:{screen}"] for key, screen in row]
            for row in _HOME_ROWS
        ]
        if router.manages(ctx):
            rows.append([[tr(language, "goals_button"), "a:mx:goals"],
                         [tr(language, "matrix_button"), "a:mx:status"]])
        state = {
            "h": [
                "violet",
                self._date(ctx, language),
                short(name, 24),
                " · ".join(facts) or tr(language, "w_calm"),
                "👋",
            ],
            "r": rows,
        }
        if speaker_rejects(router.settings) and router._may_use_assistant(ctx):
            state["p"] = tr(language, "w_alice_rejected")
        return state

    def weather(self, ctx, language: str) -> dict:
        city = self.router._city(ctx)
        found = self.forecast(ctx, language)
        refresh = [[[tr(language, "refresh"), "p:weather"]]]
        if found is None:
            note = "w_weather_off" if city else "w_no_city"
            return {
                "h": ["cloud", tr(language, "w_weather"), city or "?", "", "🌡"],
                "p": tr(language, note),
                "r": refresh,
            }
        night = found["night"]
        icon, words = describe(found["code"], language, night=night)
        today, tomorrow = found["today"], found["tomorrow"]
        after_icon, after = describe(tomorrow["code"], language)
        return {
            "h": [
                self._sky(found["code"], night),
                short(found["city"], 30),
                f"{found['temp']}°",
                f"{words} · ↑{today['high']}° ↓{today['low']}°",
                icon,
            ],
            "t": [
                [at, describe(code, language)[0], f"{temp}°"]
                for at, code, temp in found["hours"]
            ],
            "l": [
                [
                    tr(language, "w_tomorrow"),
                    [[after_icon, f"{tomorrow['low']}°…{tomorrow['high']}°", after]],
                ]
            ],
            "p": tr(language, "w_city_hint"),
            "r": refresh,
        }

    def today(self, ctx, language: str) -> dict:
        now = self._now(ctx)
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        uid = self.router._uid(ctx)
        sections = []
        events, failed = self.router.panels._event_rows(
            uid, start, start + timedelta(days=1), language
        )
        if events:
            sections.append(
                [
                    tr(language, "today_events"),
                    [["📌", short(title, 34), at] for at, title in events[:4]],
                ]
            )
        due = self.router.panels._due_today(ctx, uid)
        if due:
            rows = []
            for item in due[:3]:
                at = datetime.fromtimestamp(float(item["next_run_at"]), start.tzinfo)
                rows.append(["🔔", short(item.get("text"), 34), f"{at:%H:%M}"])
            sections.append([tr(language, "today_reminders"), rows])
        todos = self._rows_of("list_todos", uid)
        if todos:
            sections.append(
                [
                    tr(language, "today_todos"),
                    [self._todo_row(item) for item in todos[:3]],
                ]
            )
        found = self.forecast(ctx, language)
        if found:
            icon, words = describe(found["code"], language, night=found["night"])
            big, line = f"{found['temp']}°", f"{found['city']} · {words.lower()}"
        else:
            icon, big = "📅", tr(language, "today_title")
            line = "" if sections else tr(language, "today_empty")
        state = {
            "h": ["sky", self._date(ctx, language), big, short(line, 44), icon],
            "l": sections,
        }
        if failed:
            state["p"] = tr(language, "calendar_failed")
        elif found and not sections:
            state["p"] = tr(language, "today_empty")
        return state

    @staticmethod
    def _todo_row(item: dict) -> list:
        number = item.get("id")
        return [
            "▫️",
            short(item.get("text"), 34),
            "",
            [["✓", f"a:td:{number}"], ["🗑", f"!a:tx:{number}"]],
        ]

    def todos(self, ctx, language: str) -> dict:
        todos = self._rows_of("list_todos", self.router._uid(ctx))
        state = {
            "h": [
                "green",
                tr(language, "today_todos"),
                str(len(todos)),
                tr(language, "w_open"),
                "✅",
            ],
            "p": tr(language, "w_todos_hint"),
        }
        if todos:
            state["l"] = [["", [self._todo_row(item) for item in todos[:6]]]]
        return state

    def reminders(self, ctx, language: str) -> dict:
        items = self._rows_of("list_reminders", self.router._uid(ctx))
        rows = []
        for item in items[:5]:
            number = item.get("id")
            rows.append(
                [
                    "🔔",
                    short(item.get("text"), 30),
                    self.router.panels._when(item, ctx, language),
                    [["+1ч" if language == "ru" else "+1h", f"a:rs:{number}"],
                     ["🗑", f"!a:rd:{number}"]],
                ]
            )
        state = {
            "h": [
                "violet",
                tr(language, "today_reminders"),
                str(len(items)),
                tr(language, "w_active"),
                "🔔",
            ],
            "p": tr(language, "w_reminders_hint"),
        }
        if rows:
            state["l"] = [["", rows]]
        return state

    def speaker(self, ctx, language: str) -> dict:
        ready = self.router._speaker_ready()
        state = {
            "h": [
                "violet",
                tr(language, "speaker_title"),
                "Алиса" if language == "ru" else "Alice",
                tr(language, "w_speaker_on" if ready else "w_speaker_off"),
                "🔊",
            ],
        }
        if not ready:
            state["p"] = tr(language, "w_speaker_missing")
            return state
        state["k"] = len(_SPEAKER_KEYS)  # the transport rows are the big ones
        state["r"] = [
            *[[[icon, f"a:sp:{key}"] for icon, key in row] for row in _SPEAKER_KEYS],
            [[tr(language, f"spk_{key}"), f"a:sp:{key}"] for key in _PRESETS],
        ]
        state["p"] = tr(language, "w_speaker_note")
        if speaker_rejects(self.router.settings):
            state["p"] = tr(language, "w_alice_rejected")
        return state

    def work(self, ctx, language: str) -> dict:
        router = self.router
        running, recent = [], []
        if router.monitor is not None:
            try:
                running, recent, _ids = router.monitor.snapshot()
            except Exception as exc:
                log("telegram widget sessions failed", type(exc).__name__)
        jobs = router.panels._jobs(ctx.user_key)
        failed = router._failed_jobs(ctx, limit=3)
        sections = []
        if failed:
            rows = []
            for job in failed:
                number = job.get("id")
                rows.append(
                    [
                        "⚠️",
                        short(job.get("command"), 26),
                        f"#{number}",
                        [["🔁", f"a:jr:{number}"], ["✕", f"!a:jd:{number}"]],
                    ]
                )
            sections.append([tr(language, "work_failed"), rows])
        busy = [["⏳", short(s.get("title") or tr(language, "untitled"), 34), ""] for s in running[:3]]
        busy += [["⏳", short(j.get("command"), 34), f"#{j.get('id')}"] for j, on in jobs if on][:3]
        if busy:
            sections.append([tr(language, "work_running"), busy])
        shown = {job.get("id") for job in failed}
        done = [
            [
                _JOB_MARKS.get(str(job.get("status")), "⚠️"),
                short(job.get("command"), 30),
                f"#{job.get('id')}",
                [["📄", f"a:js:{job.get('id')}"]],
            ]
            for job, on in jobs
            if not on and job.get("id") not in shown and job.get("status") != "dismissed"
        ][:3]
        if done:
            sections.append([tr(language, "work_tasks"), done])
        elif recent:
            sections.append(
                [
                    tr(language, "work_recent"),
                    [["•", short(s.get("title") or tr(language, "untitled"), 34), ""] for s in recent[:3]],
                ]
            )
        state = {
            "h": [
                "red" if failed else "violet",
                tr(language, "work_title"),
                str(len(busy)),
                tr(language, "w_running_now"),
                "🛠",
            ],
            "l": sections,
        }
        if running:
            state["r"] = [[[tr(language, "stop_sessions"), "!a:stop"]]]
        return state

    def server(self, ctx, language: str) -> dict:
        health = self.router._health_snapshot() or {}
        disk, memory = health.get("disk_percent"), health.get("mem_percent")
        failed, cert = health.get("failed_units"), health.get("cert_days_left")
        uptime, load = health.get("uptime_sec"), health.get("load_1m")
        bad = bool(
            (disk or 0) >= 85
            or (memory or 0) >= 90
            or failed
            or (cert is not None and cert < 14)
        )
        gauges = [
            [tr(language, key), round(value), f"{round(value)}%"]
            for key, value in (("server_disk", disk), ("server_memory", memory))
            if value is not None
        ]
        facts = []
        if load is not None:
            facts.append(["📈", tr(language, "server_load"), f"{load:.2f}"])
        if failed is not None:
            facts.append(["⚙️", tr(language, "server_failed"), str(failed)])
        if cert is not None:
            facts.append(["🔒", tr(language, "server_cert"), str(cert)])
        known = bool(gauges or facts)
        if not known:
            big = tr(language, "server_no_data")
        else:
            big = tr(language, "w_server_bad" if bad else "w_server_ok")
        state = {
            "h": [
                "red" if bad else "green",
                tr(language, "server_title"),
                big,
                f"{tr(language, 'server_uptime')}: {_duration(uptime, language)}"
                if uptime is not None
                else "",
                "🖥",
            ],
            "g": gauges,
            "r": [[[tr(language, "refresh"), "p:server"]]],
        }
        if facts:
            state["l"] = [["", facts]]
        if speaker_rejects(self.router.settings):
            state["p"] = tr(language, "w_alice_rejected")
        return state

    def memory(self, ctx, language: str) -> dict:
        store = self.router.memory_store
        facts = []
        if store is not None:
            try:
                facts = store.list_facts(self.router._uid(ctx), limit=20) or []
            except Exception as exc:
                log("telegram widget memory failed", type(exc).__name__)
        state = {
            "h": [
                "violet",
                tr(language, "w_memory"),
                str(len(facts)),
                tr(language, "w_facts"),
                "🧠",
            ],
            "p": tr(language, "memory_hint" if facts else "memory_empty"),
        }
        if facts:
            state["l"] = [["", [["•", short(f.get("content"), 44), ""] for f in facts[:7]]]]
        return state

    def watch(self, ctx, language: str) -> dict:
        watch = self.router._watch()
        status = watch.status(language) if watch is not None else {"enabled": False}
        title = tr(language, "w_watch")
        if not status["enabled"]:
            return {
                "h": ["cloud", title, "—", "", "👀"],
                "p": tr(language, "w_watch_off"),
            }
        paused = status["paused"]
        last = status["last_at"]
        state = {
            "h": [
                "cloud" if paused else "green",
                title,
                tr(language, "w_paused" if paused else "w_on"),
                tr(language, "watch_last", time=f"{last:%H:%M}") if last else "",
                "👀",
            ],
            "l": [["", [["⚠️", short(text, 60), ""] for text in status["problems"][:3]]]],
            "r": [
                [
                    [tr(language, "watch_now"), "a:wn"],
                    [tr(language, "watch_resume"), "a:wp:on"]
                    if paused
                    else [tr(language, "watch_pause"), "a:wp:off"],
                ]
            ],
        }
        if not status["problems"]:
            del state["l"]
        return state

    def settings(self, ctx, language: str) -> dict:
        router = self.router
        rows = []
        if bool(getattr(router.voice, "tts_configured", False)):
            current = router._voice_mode(ctx)
            rows.append(
                [
                    [
                        tr(language, f"w_voice_{mode}"),
                        f"a:vo:{mode}",
                        int(mode == current),
                    ]
                    for mode in VOICE_MODES
                ]
            )
        style = router._style(ctx)
        rows.append(
            [
                [tr(language, f"style_{value}"), f"a:st:{value}", int(value == style)]
                for value in STYLES
            ]
        )
        keyboard = router._keyboard_on(ctx)
        rows.append(
            [
                [
                    tr(language, "keyboard_off" if keyboard else "keyboard_on"),
                    f"a:kb:{'off' if keyboard else 'on'}",
                ]
            ]
        )
        rows.append([[tr(language, "w_plain"), "a:wo"], [tr(language, "new_chat"), "!a:new"]])
        return {
            "h": [
                "cloud",
                tr(language, "w_settings"),
                tr(language, f"style_{style}"),
                tr(language, "w_settings_line"),
                "⚙️",
            ],
            "r": rows,
        }
