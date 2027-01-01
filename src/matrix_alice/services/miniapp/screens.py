"""What each page of the Mini App shows, read from the services the bot uses.

Text that a person or a model wrote passes through ``clean``: it is masked the
same way as in the chat. The page draws everything as plain text.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from ...core.ai import ROLES
from ...core.autonomy import AUTONOMY_LEVELS, LIMIT_DEFAULTS
from ...core.safety.redaction import redact_text
from ...core.telegram.settings import SETTING_KEYS
from ...integrations.weather.open_meteo import describe
from ...observability import log
from ..telegram.panels import (
    STYLES,
    VOICE_MODES,
    _day,
    _duration,
    speaker_rejects,
)

SCREENS = (
    "today",
    "work",
    "agents",
    "system",
    "settings",
    "plan",
    "weather",
    "speaker",
    "more",
    "server",
    "memory",
)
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


def clean_block(value, limit: int = 2000) -> str:
    text = redact_text(str(value or "")).strip()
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
                        "autonomy": clean(getattr(goal, "autonomy", ""), 20),
                        "criteria": [
                            clean(item, 200)
                            for item in (getattr(goal, "criteria", []) or [])[:8]
                        ],
                        "summary": clean(goal.summary, 600),
                        "done": done,
                        "total": len(steps),
                        "steps": [
                            {"title": clean(step.title, 200), "status": step.status}
                            for step in steps[-20:]
                        ],
                        "journal": [
                            {
                                "kind": clean(entry.get("kind"), 40),
                                "text": clean(entry.get("text"), 400),
                                "ts": float(entry.get("ts") or 0),
                            }
                            for entry in (goals.journal(goal.id, 10) or [])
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

    def _personal(self, ctx) -> dict:
        """Owner-scoped notes and the next week of personal calendar events."""
        router = self.router
        store = getattr(router, "personal_store", None)
        empty = {
            "notes": {"available": False, "items": []},
            "calendar": {"available": False, "events": []},
        }
        if store is None:
            return empty
        uid = router._uid(ctx)
        notes, events = [], []
        try:
            for item in store.list_notes(uid, limit=20)[:20]:
                notes.append(
                    {
                        "id": item.get("id"),
                        "text": clean_block(item.get("text"), 2000),
                        "created_at": float(item.get("created_at") or 0),
                    }
                )
        except Exception as exc:
            log("miniapp notes failed", type(exc).__name__)
            notes = []
        try:
            now = self._now(ctx)
            start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            end = start + timedelta(days=7)
            for item in store.list_events(
                uid, start.timestamp(), end.timestamp()
            )[:30]:
                at = datetime.fromtimestamp(
                    float(item.get("start_at") or 0), start.tzinfo
                )
                day = at.date()
                group = (
                    "today"
                    if day == now.date()
                    else "tomorrow"
                    if day == now.date() + timedelta(days=1)
                    else "later"
                )
                events.append(
                    {
                        "id": item.get("id"),
                        "title": clean(item.get("title"), 200),
                        "when": f"{at:%d.%m %H:%M}",
                        "group": group,
                        "start_at": float(item.get("start_at") or 0),
                    }
                )
        except Exception as exc:
            log("miniapp calendar failed", type(exc).__name__)
            events = []
        return {
            "notes": {"available": True, "items": notes},
            "calendar": {"available": True, "events": events},
        }

    def _effective_settings(self, ctx, keys) -> dict:
        router = self.router
        service = getattr(router, "agent_settings", None)
        surface = (
            router._surface(ctx)
            if callable(getattr(router, "_surface", None))
            else "telegram_text"
        )
        chat_id = str(getattr(ctx, "chat_id", "") or "")
        uid = (
            router._uid(ctx)
            if callable(getattr(router, "_uid", None))
            else str(getattr(ctx, "user_key", "") or "")
        )
        busy = False
        has_session = False
        if callable(getattr(router, "_state", None)):
            try:
                state = router._state(ctx)
                busy = bool(getattr(state, "busy", False))
                has_session = bool(getattr(state, "oc_session", ""))
            except Exception as exc:
                log("miniapp state read failed", type(exc).__name__)
        if busy:
            effect = "after_current"
        elif has_session:
            effect = "active_session"
        else:
            effect = "next_use"
        result = {
            "available": service is not None,
            "surface": surface,
            "scope": "chat",
            "scopes": ["chat", "channel", "user"],
            "chat_scope": chat_id,
            "busy": busy,
            "has_session": has_session,
            "effect": effect,
            "items": [],
        }
        if service is None:
            return result
        try:
            snap = service.snapshot(
                surface=surface, chat_id=chat_id, user_id=uid
            )
        except Exception as exc:
            log("miniapp settings snapshot failed", type(exc).__name__)
            result["available"] = False
            return result
        store = getattr(router, "store", None)
        targets = (
            ("chat", chat_id, surface),
            ("channel", surface, surface),
            ("user", uid, surface),
        )

        def raw_setting(scope_type, scope_id, scope_surface, key) -> str:
            if store is None or not scope_id:
                return ""
            try:
                value = store.get_setting(scope_type, scope_id, scope_surface, key)
            except Exception:
                return ""
            return "" if value is None else str(value)

        for key in keys:
            info = snap.get(key) or {}
            source = str(info.get("source") or "global")
            scopes = {
                name: raw_setting(kind, target, surf, key)
                for name, (kind, target, surf) in (
                    (item[0], item) for item in targets
                )
            }
            result["items"].append(
                {
                    "key": key,
                    "value": str(info.get("value") or ""),
                    "global": str(info.get("global") or ""),
                    "source": source,
                    "scopes": scopes,
                    "own": scopes.get("chat", ""),
                    "inherited": not source.startswith(f"chat:{chat_id}"),
                }
            )
        return result

    def _profile(self, ctx) -> dict:
        router = self.router
        surface = (
            router._surface(ctx)
            if callable(getattr(router, "_surface", None))
            else "telegram_text"
        )
        uid = (
            router._uid(ctx)
            if callable(getattr(router, "_uid", None))
            else str(getattr(ctx, "user_key", "") or "")
        )
        identity = getattr(router, "identity", None)
        linked = False
        description = ""
        channels = []
        if identity is not None:
            try:
                profile = identity.resolve_profile(
                    getattr(ctx, "user_key", ""), channel="telegram"
                )
                linked = bool(profile.linked)
                channels = [
                    clean(channel, 40) for channel in profile.linked_channels
                ]
            except Exception as exc:
                log("miniapp profile failed", type(exc).__name__)
            try:
                description = clean(identity.describe(ctx.user_key), 400)
            except Exception:
                description = ""
        return {
            "user_id": clean(getattr(ctx, "user_key", ""), 120),
            "canonical_id": clean(uid, 120),
            "chat_id": clean(getattr(ctx, "chat_id", ""), 80),
            "role": clean(getattr(ctx, "role", "") or "user", 40),
            "surface": clean(surface, 40),
            "timezone": clean(
                router._tz_name(ctx)
                if callable(getattr(router, "_tz_name", None))
                else str(
                    getattr(getattr(router, "settings", None), "user_timezone", "")
                    or "UTC"
                ),
                80,
            ),
            "linked": linked,
            "channels": channels,
            "identity_available": identity is not None,
            "description": description,
        }

    def _preferences(self, ctx) -> dict:
        router = self.router
        service = getattr(router, "preferences", None)
        available = bool(
            service is not None and getattr(service, "enabled", False)
        )
        prefs = None
        if service is not None:
            try:
                prefs = service.get(
                    getattr(ctx, "user_key", "") or getattr(ctx, "user_id", "")
                )
            except Exception as exc:
                log("miniapp preferences failed", type(exc).__name__)
        if prefs is None:
            return {"available": False}
        return {
            "available": available,
            "response_style": clean(getattr(prefs, "response_style", ""), 40),
            "avoid_tech": bool(getattr(prefs, "avoid_tech", False)),
            "prefer_telegram": bool(getattr(prefs, "prefer_telegram", False)),
            "quiet": bool(getattr(prefs, "quiet", False)),
            "quiet_start": clean(getattr(prefs, "quiet_start", ""), 8),
            "quiet_end": clean(getattr(prefs, "quiet_end", ""), 8),
            "timezone": clean(getattr(prefs, "timezone", ""), 80),
        }

    def _notifications(self, ctx) -> dict:
        store = getattr(self.router, "store", None)
        chat_id = str(getattr(ctx, "chat_id", "") or "")
        result = {
            "available": bool(store is not None and chat_id),
            "enabled": True,
            "quiet_start": "",
            "quiet_end": "",
            "muted_until": "",
        }
        if store is None or not chat_id:
            return result
        try:
            record = store.get_chat(chat_id) or {}
        except Exception as exc:
            log("miniapp notifications failed", type(exc).__name__)
            return result
        muted = record.get("muted_until")
        muted_text = ""
        if muted:
            try:
                ts = float(muted)
                if ts > float(self.router._now()):
                    muted_text = datetime.fromtimestamp(
                        ts, self._now(ctx).tzinfo
                    ).strftime("%d.%m %H:%M")
            except (TypeError, ValueError, OSError, OverflowError):
                muted_text = ""
        result.update(
            {
                "enabled": bool(record.get("notifications_enabled", True)),
                "quiet_start": clean(record.get("quiet_start"), 8),
                "quiet_end": clean(record.get("quiet_end"), 8),
                "muted_until": muted_text,
            }
        )
        return result

    def _integrations(self, ctx) -> list:
        router = self.router
        console = self._matrix_console(ctx)
        settings = router.settings
        yandex = getattr(getattr(router, "speaker", None), "yandex", None)
        voice = getattr(router, "voice", None)
        identity = getattr(router, "identity", None)
        preferences = getattr(router, "preferences", None)
        return [
            {
                "id": "opencode",
                "ready": getattr(router, "opencode", None) is not None,
            },
            {
                "id": "opencode_go",
                "ready": getattr(router, "opencode_go", None) is not None,
            },
            {
                "id": "models",
                "ready": bool(
                    console is not None and getattr(console, "hub", None) is not None
                ),
            },
            {
                "id": "telegram",
                "ready": bool(
                    getattr(router, "channel", None) is not None
                    or getattr(router, "client", None) is not None
                    or str(getattr(settings, "telegram_bot_token", "") or "")
                ),
            },
            {
                "id": "yandex",
                "ready": bool(
                    getattr(yandex, "available", False)
                    or getattr(settings, "yandex_x_token", "")
                ),
            },
            {
                "id": "weather",
                "ready": getattr(router, "weather", None) is not None,
            },
            {
                "id": "voice",
                "ready": bool(
                    getattr(voice, "tts_configured", False)
                    or getattr(voice, "stt_configured", False)
                ),
            },
            {
                "id": "memory",
                "ready": getattr(router, "memory_store", None) is not None,
            },
            {
                "id": "goals",
                "ready": bool(
                    console is not None and getattr(console, "goals", None) is not None
                ),
            },
            {
                "id": "devices",
                "ready": bool(
                    console is not None and getattr(console, "nodes", None) is not None
                ),
            },
            {
                "id": "extensions",
                "ready": bool(
                    console is not None
                    and getattr(console, "extensions", None) is not None
                ),
            },
            {
                "id": "identity",
                "ready": bool(
                    identity is not None and getattr(identity, "enabled", False)
                ),
            },
            {
                "id": "preferences",
                "ready": bool(
                    preferences is not None
                    and getattr(preferences, "enabled", False)
                ),
            },
        ]

    def _matrix_console(self, ctx):
        console = getattr(self.router, "console", None)
        manages = getattr(self.router, "manages", None)
        if console is None:
            return None
        if callable(manages):
            try:
                if not manages(ctx):
                    return None
            except Exception:
                return None
        return console

    def _opencode_catalog(self) -> dict:
        service = getattr(self.router, "agent_settings", None)
        result = {
            "available": False,
            "agents": [],
            "models": [],
            "agents_error": False,
            "models_error": False,
        }
        if service is None:
            return result
        try:
            raw_agents = service.list_agents() or []
            for agent in raw_agents:
                if not isinstance(agent, dict):
                    continue
                try:
                    if service.is_service_agent(agent):
                        continue
                except Exception:
                    continue
                agent_id = str(agent.get("id") or "").strip()
                if not agent_id:
                    continue
                result["agents"].append(
                    {
                        "id": clean(agent_id, 64),
                        "name": clean(agent.get("name") or agent_id, 120),
                        "description": clean(agent.get("description"), 300),
                        "mode": clean(agent.get("mode"), 20),
                    }
                )
        except Exception as exc:
            log("miniapp opencode agents failed", type(exc).__name__)
            result["agents_error"] = True
        try:
            raw_models = service.list_models() or []
            for model in raw_models:
                if not isinstance(model, dict):
                    continue
                provider = str(model.get("provider") or "").strip()
                model_id = str(model.get("id") or "").strip()
                key = str(model.get("key") or "").strip()
                if not key and provider and model_id:
                    key = f"{provider}/{model_id}"
                if not key:
                    continue
                if str(model.get("type") or "chat").strip().lower() not in (
                    "",
                    "chat",
                    "all",
                ):
                    continue
                variants = model.get("variants") or []
                if isinstance(variants, dict):
                    variants = list(variants)
                result["models"].append(
                    {
                        "key": clean(key, 200),
                        "name": clean(model.get("name") or key, 160),
                        "provider": clean(provider, 80),
                        "variants": [
                            clean(item, 60)
                            for item in variants[:20]
                            if isinstance(item, str) and item.strip()
                        ],
                    }
                )
        except Exception as exc:
            log("miniapp opencode models failed", type(exc).__name__)
            result["models_error"] = True
        result["available"] = not (
            result["agents_error"] and result["models_error"]
        )
        return result

    def _direct_models(self) -> list[dict]:
        service = getattr(self.router, "agent_settings", None)
        if service is None:
            return []
        try:
            raw = service.list_direct_models() or []
        except Exception as exc:
            log("miniapp direct models failed", type(exc).__name__)
            return []
        found = []
        seen = set()
        for model in raw:
            if not isinstance(model, dict):
                continue
            ident = str(model.get("id") or model.get("modelID") or "").strip()
            if not ident:
                key = str(model.get("key") or "").strip()
                ident = key.split("/", 1)[1] if "/" in key else key
            if not ident or ident in seen:
                continue
            seen.add(ident)
            variants = model.get("variants") or []
            if isinstance(variants, dict):
                variants = list(variants)
            found.append(
                {
                    "key": clean(ident, 200),
                    "name": clean(model.get("name") or ident, 160),
                    "provider": clean(model.get("provider") or "opencode-go", 80),
                    "variants": [
                        clean(item, 60)
                        for item in variants[:20]
                        if isinstance(item, str) and item.strip()
                    ],
                }
            )
        return found

    def _watch_state(self, ctx, language: str) -> dict:
        router = self.router
        watch = router._watch() if callable(getattr(router, "_watch", None)) else None
        state = {"available": False}
        try:
            owns = callable(getattr(router, "_owns_watch", None)) and router._owns_watch(ctx)
        except Exception:
            owns = False
        if watch is not None and owns:
            try:
                status = watch.status(language)
                last = status.get("last_at")
                state = {
                    "available": bool(status["enabled"]),
                    "paused": bool(status.get("paused")),
                    "last": f"{last:%H:%M}" if last else "",
                    "problems": [
                        clean(text, 200) for text in status.get("problems", [])[:5]
                    ],
                    "watching": list(status.get("watching", [])),
                }
            except Exception as exc:
                log("miniapp watch status failed", type(exc).__name__)
        return state

    def _plan_data(self, ctx, language: str) -> dict:
        router, panels = self.router, self.router.panels
        uid = router._uid(ctx)
        open_, done = self._todos(ctx)
        today = self._now(ctx).date()
        zone = panels._zone(ctx)
        reminders = []
        for item in panels._rows_of("list_reminders", uid)[:60]:
            kind = str(item.get("kind") or "once")
            try:
                date = datetime.fromtimestamp(
                    float(item.get("next_run_at")), zone
                ).date()
            except (TypeError, ValueError, OverflowError, OSError):
                date = today
            group = (
                "today"
                if date <= today
                else "tomorrow"
                if date == today + timedelta(days=1)
                else "later"
            )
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
        # Include more recent jobs as past runs, without losing the active ones.
        seen_jobs = {job.get("id") for job, _on in jobs}
        recent = []
        service = getattr(router, "jobs", None)
        if service is not None and callable(getattr(service, "recent", None)):
            try:
                for job in service.recent(ctx.user_key, limit=20) or []:
                    if (
                        isinstance(job, dict)
                        and str(job.get("user_id") or "") == str(ctx.user_key)
                        and job.get("id") not in seen_jobs
                    ):
                        seen_jobs.add(job.get("id"))
                        recent.append((job, False))
            except Exception as exc:
                log("miniapp recent jobs failed", type(exc).__name__)
        jobs = jobs + recent
        failed = self._failed_jobs(ctx, limit=20)
        shown = {job.get("id") for job in failed}
        work = {
            "sessions": self._sessions(),
            "running": [
                {"id": job.get("id"), "title": self._job_title(job)}
                for job, on in jobs
                if on and not _unresolved_status(job)
            ],
            "failed": [
                {
                    "id": job.get("id"),
                    "title": self._job_title(job),
                    "status": clean(job.get("status"), 40),
                }
                for job in failed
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
                {
                    "id": job.get("id"),
                    "title": self._job_title(job),
                    "ok": job.get("status") == "done",
                    "status": clean(job.get("status"), 40),
                    "finished_at": job.get("finished_at") or job.get("started_at") or 0,
                }
                for job, on in jobs
                if not on
                and job.get("id") not in shown
                and job.get("status") != "dismissed"
                and not _unresolved_status(job)
            ][:20],
        }
        return {
            "tasks": open_,
            "done": done,
            "reminders": reminders,
            "goals": self._goals(ctx, language),
            "work": work,
            "working_dir": clean(
                getattr(router.settings, "opencode_dir", ""), 300
            ),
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
        personal = self._personal(ctx)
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
            "notes": personal["notes"],
            "calendar": personal["calendar"],
        }

    def plan(self, ctx, language: str) -> dict:
        return self._plan_data(ctx, language)

    def work(self, ctx, language: str) -> dict:
        return self._plan_data(ctx, language)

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
        health["watch"] = self._watch_state(ctx, language)
        return health

    def agents(self, ctx, language: str) -> dict:
        router = self.router
        catalog = self._opencode_catalog()
        console = self._matrix_console(ctx)
        config = getattr(console, "config", None)
        hub = getattr(console, "hub", None)
        roles = []
        providers = []
        paid = False
        if hub is not None:
            try:
                for row in hub.describe_roles():
                    roles.append(
                        {
                            "role": clean(row.get("role"), 40),
                            "title_ru": clean(row.get("title_ru"), 100),
                            "title_en": clean(row.get("title_en"), 100),
                            "model": clean(row.get("model"), 200),
                            "effort": clean(row.get("effort"), 40),
                            "fallback": [
                                clean(item, 200)
                                for item in (row.get("fallback") or [])[:8]
                            ],
                            "ready": bool(row.get("ready")),
                            "own": {
                                key: clean(value, 200)
                                for key, value in (row.get("own") or {}).items()
                                if key in ("model", "effort", "max_tokens")
                                and not isinstance(value, (list, dict))
                            },
                            "own_fallback": [
                                clean(item, 200)
                                for item in (((row.get("own") or {}).get("fallback")) or [])[:8]
                                if isinstance(item, str) and item.strip()
                            ],
                            "parent": clean(
                                getattr(ROLES.get(row.get("role")), "parent", ""),
                                40,
                            ),
                            "needs_tools": bool(
                                getattr(ROLES.get(row.get("role")), "needs_tools", False)
                            ),
                        }
                    )
            except Exception as exc:
                log("miniapp roles failed", type(exc).__name__)
            try:
                for row in hub.describe_providers():
                    providers.append(
                        {
                            "id": clean(row.get("id"), 60),
                            "kind": clean(row.get("kind"), 40),
                            "billing": clean(row.get("billing"), 40),
                            "enabled": bool(row.get("enabled")),
                            "ready": bool(row.get("ready")),
                            "has_key": bool(row.get("has_key")),
                            "models": int(row.get("models") or 0),
                        }
                    )
            except Exception as exc:
                log("miniapp providers failed", type(exc).__name__)
        if config is not None:
            try:
                paid = bool(getattr(config, "allow_paid_fallback", False))
            except Exception:
                paid = False
        limits = []
        if config is not None:
            for name, default in LIMIT_DEFAULTS.items():
                try:
                    value = config.limit(name)
                except Exception:
                    value = default
                limits.append(
                    {
                        "name": name,
                        "value": value,
                        "default": default,
                        "changed": value != default,
                    }
                )
        level = ""
        if config is not None:
            try:
                level = str(config.autonomy)
            except Exception:
                level = ""
        executor = "opencode"
        if config is not None:
            try:
                executor = str(config.get("executor", "opencode") or "opencode")
            except Exception:
                executor = "opencode"
        executor_options = ["opencode"]
        nodes = getattr(console, "nodes", None)
        if nodes is not None:
            try:
                for node in nodes.nodes():
                    executor_options.append("node:" + clean(node.name, 40))
            except Exception:
                pass
        extensions = getattr(console, "extensions", None)
        if extensions is not None:
            try:
                for row in extensions.describe():
                    if row.get("status") != "broken":
                        executor_options.append("ext:" + str(row.get("id") or ""))
            except Exception:
                pass
        return {
            "available": catalog["available"] or console is not None,
            "management": console is not None,
            "opencode": catalog,
            "direct_models": self._direct_models(),
            "settings": self._effective_settings(
                ctx, ("agent", "agent_model", "direct_model")
            ),
            "roles": roles,
            "providers": providers,
            "paid_fallback": paid,
            "autonomy": {
                "level": level,
                "levels": list(AUTONOMY_LEVELS),
                "available": config is not None,
            },
            "limits": limits,
            "executor": executor,
            "executor_options": executor_options,
        }

    def system(self, ctx, language: str) -> dict:
        router, panels = self.router, self.router.panels
        now = self._now(ctx)
        health = self._health()
        seconds = health.pop("uptime_sec")
        health["uptime"] = "" if seconds is None else _duration(seconds, language)
        health["watch"] = self._watch_state(ctx, language)
        console = self._matrix_console(ctx)
        usage_store = getattr(console, "usage", None)
        if usage_store is None:
            usage_store = getattr(router, "usage", None)
        usage = {"days": 7, "rows": [], "totals": {}}
        if usage_store is not None:
            try:
                ts = float(router._now()) if callable(getattr(router, "_now", None)) else now.timestamp()
                since = ts - ts % 86400 - 6 * 86400
                rows = []
                for row in usage_store.summary(since)[:40]:
                    rows.append(
                        {
                            "provider": clean(row.get("provider"), 80),
                            "model": clean(row.get("model"), 160),
                            "role": clean(row.get("role"), 60),
                            "calls": int(row.get("calls") or 0),
                            "errors": int(row.get("errors") or 0),
                            "input_tokens": int(row.get("input_tokens") or 0),
                            "output_tokens": int(row.get("output_tokens") or 0),
                            "cost_usd": (
                                None
                                if row.get("cost_usd") is None
                                else round(float(row.get("cost_usd") or 0), 6)
                            ),
                            "estimated": bool(row.get("estimated")),
                        }
                    )
                totals = usage_store.totals_since(since) or {}
                usage = {
                    "days": 7,
                    "rows": rows,
                    "totals": {
                        "background_tokens": int(
                            totals.get("background_tokens") or 0
                        ),
                        "cost_usd": round(float(totals.get("cost_usd") or 0), 6),
                    },
                }
            except Exception as exc:
                log("miniapp usage failed", type(exc).__name__)

        events_store = getattr(console, "events", None)
        events = []
        if events_store is not None:
            try:
                for row in events_store.recent(limit=20)[:20]:
                    created = float(row.get("created_at") or 0)
                    try:
                        when = datetime.fromtimestamp(created, now.tzinfo).strftime(
                            "%d.%m %H:%M"
                        )
                    except (TypeError, ValueError, OSError, OverflowError):
                        when = ""
                    events.append(
                        {
                            "id": row.get("id"),
                            "type": clean(row.get("type"), 120),
                            "subject": clean(row.get("subject"), 300),
                            "source": clean(row.get("source"), 80),
                            "status": clean(row.get("status"), 40),
                            "outcome": clean(row.get("outcome"), 300),
                            "when": when,
                        }
                    )
            except Exception as exc:
                log("miniapp events failed", type(exc).__name__)

        audit_service = getattr(console, "audit", None) or getattr(
            router, "audit", None
        )
        audit = []
        if audit_service is not None:
            try:
                for row in audit_service.recent(limit=20)[:20]:
                    ts = float(row.get("ts") or 0)
                    try:
                        when = datetime.fromtimestamp(ts, now.tzinfo).strftime(
                            "%d.%m %H:%M"
                        )
                    except (TypeError, ValueError, OSError, OverflowError):
                        when = ""
                    audit.append(
                        {
                            "id": row.get("id"),
                            "action": clean(row.get("action"), 100),
                            "channel": clean(row.get("channel"), 60),
                            "risk": clean(row.get("risk"), 80),
                            "decision": clean(row.get("decision"), 60),
                            "summary": clean(row.get("summary"), 300),
                            "when": when,
                        }
                    )
            except Exception as exc:
                log("miniapp audit failed", type(exc).__name__)

        nodes_service = getattr(console, "nodes", None)
        nodes = {"available": nodes_service is not None, "items": [], "jobs": []}
        if nodes_service is not None:
            try:
                for node in nodes_service.nodes():
                    try:
                        online = bool(nodes_service.online(node))
                    except Exception:
                        online = False
                    state = str(getattr(node, "status", "") or "")
                    if state == "approved":
                        state = "online" if online else "offline"
                    nodes["items"].append(
                        {
                            "name": clean(getattr(node, "name", ""), 60),
                            "platform": clean(getattr(node, "platform", ""), 80),
                            "status": clean(state, 40),
                            "online": online,
                            "capabilities": [
                                clean(item, 80)
                                for item in (getattr(node, "capabilities", []) or [])[:40]
                            ],
                            "allowed": [
                                clean(item, 80)
                                for item in (getattr(node, "allowed", []) or [])[:40]
                            ],
                            "usable": [
                                clean(item, 80)
                                for item in node.usable()[:40]
                            ],
                        }
                    )
                names = {node.id: node.name for node in nodes_service.nodes()}
                store = getattr(nodes_service, "store", None)
                if store is not None:
                    for job in store.jobs(limit=10)[:10]:
                        nodes["jobs"].append(
                            {
                                "id": job.id,
                                "node": clean(names.get(job.node_id, "?"), 60),
                                "capability": clean(job.capability, 80),
                                "status": clean(job.status, 40),
                                "result": clean(job.result, 400),
                            }
                        )
            except Exception as exc:
                log("miniapp nodes failed", type(exc).__name__)

        ext_service = getattr(console, "extensions", None)
        extensions = {"available": ext_service is not None, "items": []}
        if ext_service is not None:
            try:
                manifests = {}
                try:
                    scanned = ext_service.scan()
                    manifests = {
                        ident: item[0]
                        for ident, item in scanned.items()
                        if item and item[0] is not None
                    }
                except Exception:
                    manifests = {}
                for row in ext_service.describe():
                    manifest = manifests.get(row.get("id"))
                    extensions["items"].append(
                        {
                            "id": clean(row.get("id"), 60),
                            "name": clean(row.get("name"), 120),
                            "version": clean(row.get("version"), 40),
                            "status": clean(row.get("status"), 40),
                            "problem": clean(row.get("problem"), 300),
                            "provides": [
                                clean(item, 40)
                                for item in (row.get("provides") or [])[:20]
                            ],
                            "permissions": (
                                clean_block(manifest.permissions(), 2000)
                                if manifest is not None
                                else ""
                            ),
                            "fingerprint": (
                                manifest.fingerprint()
                                if manifest is not None
                                else ""
                            ),
                        }
                    )
            except Exception as exc:
                log("miniapp extensions failed", type(exc).__name__)

        return {
            "health": health,
            "usage": usage,
            "events": events,
            "audit": audit,
            "nodes": nodes,
            "extensions": extensions,
            "speaker": {
                "ready": bool(router._speaker_ready()),
                "rejected": bool(speaker_rejects(router.settings)),
            },
        }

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
        keyboard = bool(
            router._keyboard_on(ctx)
            if getattr(ctx, "is_private", False)
            and callable(getattr(router, "_keyboard_on", None))
            else False
        )
        return {
            "voice": voice,
            "style": {"value": router._style(ctx), "options": list(STYLES)},
            "city": router._city(ctx),
            "weather": router.weather is not None and router.store is not None,
            "keyboard": keyboard,
            "settings": self._effective_settings(ctx, SETTING_KEYS),
            "notifications": self._notifications(ctx),
            "preferences": self._preferences(ctx),
            "profile": self._profile(ctx),
            "integrations": self._integrations(ctx),
        }
