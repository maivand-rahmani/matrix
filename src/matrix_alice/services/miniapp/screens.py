"""What each page of the Mini App shows, read from the services the bot uses.

Text that a person or a model wrote passes through ``clean``: it is masked the
same way as in the chat. The page draws everything as plain text.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from ...core.safety.redaction import redact_text
from ...integrations.weather.open_meteo import describe
from ...observability import log
from ..telegram.panels import (
    STYLES,
    VOICE_MODES,
    _day,
    _duration,
    speaker_rejects,
)

SCREENS = ("today", "plan", "weather", "speaker", "more", "server", "memory", "settings")
_REPEATING = ("daily", "weekdays", "weekly")
# Stored statuses that still need a person to check what happened, mapped to
# the status the Mini App reports.  Crash recovery moves an orphaned running
# job to ``retry``, which run.get reports as unknown rather than finished.
_UNRESOLVED_JOB_STATUSES = {
    "cancel_requested": "cancel_requested",
    "unknown": "unknown",
    "retry": "unknown",
}


def _unresolved_status(job: dict) -> str:
    return _UNRESOLVED_JOB_STATUSES.get(str(job.get("status") or ""), "")


def clean(value, limit: int = 300) -> str:
    text = " ".join(redact_text(str(value or "")).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def sky(code) -> str:
    """The drawing the page uses for a WMO weather code."""
    for name, codes in (
        ("clear", (0, 1)),
        ("partly", (2,)),
        ("cloud", (3,)),
        ("fog", (45, 48)),
        ("drizzle", (51, 53, 55, 56, 57)),
        ("snow", (71, 73, 75, 77, 85, 86)),
        ("storm", (95, 96, 97, 99)),
        ("rain", (61, 63, 65, 66, 67, 80, 81, 82)),
    ):
        if code in codes:
            return name
    return "cloud"


class Screens:
    def __init__(self, router):
        self.router = router

    def build(self, screen: str, ctx, language: str) -> dict:
        if screen not in SCREENS:
            screen = "today"
        return getattr(self, screen)(ctx, language)

    # -- shared reads ------------------------------------------------------

    def _now(self, ctx) -> datetime:
        return self.router.panels._now(ctx)

    def _todos(self, ctx) -> tuple[list, list]:
        """Open tasks and the ones finished today."""
        midnight = self._now(ctx).replace(hour=0, minute=0, second=0, microsecond=0)
        rows = self.router.panels._rows_of("list_todos", self.router._uid(ctx), True)
        open_ = [self._todo(item) for item in rows if not item.get("done")]
        done = [
            self._todo(item)
            for item in rows
            if item.get("done") and float(item.get("done_at") or 0) >= midnight.timestamp()
        ]
        return open_, done

    @staticmethod
    def _todo(item: dict) -> dict:
        return {"id": item.get("id"), "text": clean(item.get("text"))}

    def _goals(self, ctx, language: str) -> dict | None:
        """The owner's long goals; None when this part is off."""
        router = self.router
        console = router.console
        if console is None or console.goals is None or not router.manages(ctx):
            return None
        goals, user = console.goals, ctx.user_key
        try:
            items = []
            for goal in goals.list(user)[:20]:
                steps = goals.steps(goal.id)
                done = sum(1 for step in steps if step.status == "done")
                items.append(
                    {
                        "id": goal.id,
                        "title": clean(goal.title, 200),
                        "about": clean(goal.description, 600),
                        "status": goal.status,
                        "priority": goal.priority,
                        "deadline": goal.deadline,
                        "summary": clean(goal.summary, 600),
                        "done": done,
                        "total": len(steps),
                        "steps": [
                            {"title": clean(step.title, 200), "status": step.status}
                            for step in steps[-20:]
                        ],
                    }
                )
            # The whole instruction is shown: this is what gets approved.
            approvals = [
                {
                    "id": step.id,
                    "goal": clean(goal.title, 120),
                    "title": clean(step.title, 200),
                    "what": clean(step.instructions, 1500),
                    "destructive": bool(step.destructive),
                }
                for goal, step in goals.approvals(user)[:10]
            ]
            questions = [
                {"id": step.id, "goal": clean(goal.title, 120), "question": clean(step.instructions, 900)}
                for goal, step in goals.questions(user)[:10]
            ]
        except Exception as exc:
            log("miniapp goals failed", type(exc).__name__)
            return None
        return {"items": items, "approvals": approvals, "questions": questions}

    def _sessions(self) -> list:
        monitor = self.router.monitor
        if monitor is None:
            return []
        try:
            running, _recent, _ids = monitor.snapshot()
        except Exception as exc:
            log("miniapp sessions failed", type(exc).__name__)
            return []
        return [{"title": clean(item.get("title"), 160)} for item in running[:8]]

    def _failed_jobs(self, ctx, limit: int = 20) -> list:
        """Failed jobs belonging to this exact Telegram user."""
        service = self.router.jobs
        if service is None:
            return []
        try:
            rows = list(service.failed(ctx.user_key, limit=limit) or [])
        except Exception as exc:
            log("miniapp jobs failed", type(exc).__name__)
            return []
        return [
            job
            for job in rows
            if isinstance(job, dict)
            and str(job.get("user_id") or "") == str(ctx.user_key)
        ]

    @staticmethod
    def _job_title(job: dict) -> str:
        title = str(job.get("command") or "")
        session_id = str(job.get("session_id") or "").strip()
        if session_id:
            values = {session_id, " ".join(session_id.split())}
            for value in sorted(values, key=len, reverse=True):
                if value:
                    title = title.replace(value, "[REDACTED]")
        import re

        title = re.sub(r"\bses_[A-Za-z0-9_-]+", "[REDACTED]", title)
        return clean(title, 160)

    def _weather(self, ctx, language: str) -> dict | None:
        client, city = self.router.weather, self.router._city(ctx)
        found = client.forecast(city, language) if client is not None and city else None
        if found is None:
            return None
        night = bool(found["night"])
        today = found["today"]

        def hour(at, code, temp, dark=night) -> dict:
            return {"at": at, "temp": temp, "sky": sky(code), "night": bool(dark)}

        start = self._now(ctx).date()
        days = []
        for index, item in enumerate(found.get("days") or [today, found["tomorrow"]]):
            try:
                date = datetime.strptime(item.get("date", ""), "%Y-%m-%d").date()
            except ValueError:
                date = start + timedelta(days=index)
            days.append(
                {
                    "date": date.isoformat(),
                    "high": item["high"],
                    "low": item["low"],
                    "sky": sky(item["code"]),
                    "words": describe(item["code"], language)[1],
                }
            )
        hours = found.get("day_hours") or found["hours"]
        return {
            "city": found["city"],
            "temp": found["temp"],
            "sky": sky(found["code"]),
            "night": night,
            "words": describe(found["code"], language)[1],
            "high": today["high"],
            "low": today["low"],
            "feels": found.get("feels"),
            "humidity": found.get("humidity"),
            "wind": found.get("wind"),
            "sunrise": found.get("sunrise", ""),
            "sunset": found.get("sunset", ""),
            "hours": [hour(*item) for item in hours],
            "days": days,
        }

    def _health(self) -> dict:
        health = self.router._health_snapshot() or {}
        disk, memory = health.get("disk_percent"), health.get("mem_percent")
        failed, cert = health.get("failed_units"), health.get("cert_days_left")
        problems = [
            name
            for name, bad in (
                ("disk", (disk or 0) >= 85),
                ("memory", (memory or 0) >= 90),
                ("units", bool(failed)),
                ("cert", cert is not None and cert < 14),
            )
            if bad
        ]
        return {
            "known": any(value is not None for value in (disk, memory, failed, cert)),
            "problems": problems,
            "disk": None if disk is None else round(disk),
            "memory": None if memory is None else round(memory),
            "failed_units": failed,
            "cert": cert,
            "load": health.get("load_1m"),
            "uptime_sec": health.get("uptime_sec"),
        }

    # -- pages -------------------------------------------------------------

    def today(self, ctx, language: str) -> dict:
        router, panels = self.router, self.router.panels
        now = self._now(ctx)
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        uid = router._uid(ctx)
        events, calendar_failed = panels._event_rows(
            uid, start, start + timedelta(days=1), language
        )
        timeline = [
            {"time": at, "title": clean(title, 160), "kind": "event"} for at, title in events[:12]
        ]
        for item in panels._due_today(ctx, uid)[:12]:
            at = datetime.fromtimestamp(float(item["next_run_at"]), start.tzinfo)
            timeline.append(
                {"time": f"{at:%H:%M}", "title": clean(item.get("text"), 160), "kind": "reminder",
                 "id": item.get("id")}
            )
        timeline.sort(key=lambda row: row["time"] if row["time"][:1].isdigit() else "")
        open_, done = self._todos(ctx)

        attention = []
        goals = self._goals(ctx, language)
        if goals and goals["approvals"]:
            attention.append({"kind": "approvals", "count": len(goals["approvals"])})
        if goals and goals["questions"]:
            attention.append({"kind": "questions", "count": len(goals["questions"])})
        failed = self._failed_jobs(ctx)
        if failed:
            attention.append({"kind": "jobs", "count": len(failed)})
        health = self._health()
        if health["problems"]:
            attention.append({"kind": "server", "problems": health["problems"]})
        if speaker_rejects(router.settings):
            attention.append({"kind": "speaker"})
        return {
            "date": _day(now, language),
            "hour": now.hour,
            "time": f"{now:%H:%M}",
            "weather": self._weather(ctx, language),
            "city": router._city(ctx),
            "attention": attention,
            "tasks": open_[:4],
            "open": len(open_),
            "done": len(done),
            "timeline": timeline,
            "calendar_failed": calendar_failed,
        }

    def plan(self, ctx, language: str) -> dict:
        router, panels = self.router, self.router.panels
        uid = router._uid(ctx)
        open_, done = self._todos(ctx)
        today = self._now(ctx).date()
        zone = panels._zone(ctx)
        reminders = []
        for item in panels._rows_of("list_reminders", uid)[:60]:
            kind = str(item.get("kind") or "once")
            try:
                date = datetime.fromtimestamp(float(item.get("next_run_at")), zone).date()
            except (TypeError, ValueError, OverflowError, OSError):
                date = today
            group = "today" if date <= today else "tomorrow" if date == today + timedelta(days=1) else "later"
            reminders.append(
                {
                    "id": item.get("id"),
                    "text": clean(item.get("text")),
                    "when": panels._when(item, ctx, language),
                    "group": group,
                    "repeat": kind in _REPEATING,
                    "agent": item.get("action_kind") == "agent",
                }
            )
        jobs = [
            (job, on)
            for job, on in panels._jobs(ctx.user_key)
            if isinstance(job, dict)
            and str(job.get("user_id") or "") == str(ctx.user_key)
        ]
        failed = self._failed_jobs(ctx, limit=10)
        shown = {job.get("id") for job in failed}
        work = {
            "sessions": self._sessions(),
            "running": [
                {"id": job.get("id"), "title": self._job_title(job)}
                for job, on in jobs
                if on and not _unresolved_status(job)
            ],
            "failed": [
                {"id": job.get("id"), "title": self._job_title(job)} for job in failed
            ],
            "unresolved": [
                {
                    "id": job.get("id"),
                    "title": self._job_title(job),
                    "status": _unresolved_status(job),
                }
                for job, _on in jobs
                if _unresolved_status(job)
            ],
            "done": [
                {"id": job.get("id"), "title": self._job_title(job),
                 "ok": job.get("status") == "done"}
                for job, on in jobs
                if not on
                and job.get("id") not in shown
                and job.get("status") != "dismissed"
                and not _unresolved_status(job)
            ],
        }
        return {
            "tasks": open_,
            "done": done,
            "reminders": reminders,
            "goals": self._goals(ctx, language),
            "work": work,
        }

    def weather(self, ctx, language: str) -> dict:
        return {
            "city": self.router._city(ctx),
            "weather": self._weather(ctx, language),
            "available": self.router.weather is not None,
        }

    def speaker(self, ctx, language: str) -> dict:
        return {
            "ready": self.router._speaker_ready(),
            "rejected": speaker_rejects(self.router.settings),
        }

    def more(self, ctx, language: str) -> dict:
        health = self._health()
        return {
            "server": {"known": health["known"], "problems": health["problems"]},
            "memory": len(self._facts(ctx)),
        }

    def server(self, ctx, language: str) -> dict:
        health = self._health()
        seconds = health.pop("uptime_sec")
        health["uptime"] = "" if seconds is None else _duration(seconds, language)
        watch = self.router._watch()
        state = {"available": False}
        if watch is not None and self.router._owns_watch(ctx):
            status = watch.status(language)
            last = status.get("last_at")
            state = {
                "available": bool(status["enabled"]),
                "paused": bool(status.get("paused")),
                "last": f"{last:%H:%M}" if last else "",
                "problems": [clean(text, 200) for text in status.get("problems", [])[:5]],
                "watching": list(status.get("watching", [])),
            }
        health["watch"] = state
        return health

    def _facts(self, ctx) -> list:
        store = self.router.memory_store
        if store is None:
            return []
        try:
            return store.list_facts(self.router._uid(ctx), limit=200) or []
        except Exception as exc:
            log("miniapp memory failed", type(exc).__name__)
            return []

    def memory(self, ctx, language: str) -> dict:
        return {
            "available": self.router.memory_store is not None,
            "facts": [
                {"id": fact.get("id"), "text": clean(fact.get("content"), 500), "kind": fact.get("kind")}
                for fact in self._facts(ctx)
            ],
        }

    def settings(self, ctx, language: str) -> dict:
        router = self.router
        voice = None
        if bool(getattr(router.voice, "tts_configured", False)):
            voice = {"value": router._voice_mode(ctx), "options": list(VOICE_MODES)}
        return {
            "voice": voice,
            "style": {"value": router._style(ctx), "options": list(STYLES)},
            "city": router._city(ctx),
            "weather": router.weather is not None and router.store is not None,
        }
