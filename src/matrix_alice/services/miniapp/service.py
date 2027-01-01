"""The Mini App's server side: the page, and one endpoint behind it.

Every call carries Telegram's signed launch data and only the bot's owner is
answered. Buttons run the same router and store methods as the chat buttons.
"""

from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from ...core.ai import ROLES
from ...core.ai.models import BILLINGS
from ...core.autonomy import AUTONOMY_LEVELS, LIMIT_DEFAULTS
from ...core.planning import parse_event, parse_reminder
from ...core.preferences import RESPONSE_STYLES, canonical_timezone_name
from ...core.safety.redaction import redact_text
from ...core.telegram.models import TelegramContext
from ...core.telegram.settings import SURFACES
from ...observability import log
from ..config.service import ConfigError
from ..extensions import ExtensionError
from ..goals import GoalError
from ..nodes import NodeError
from ..telegram.panels import SPEAKER_COMMANDS, STYLES, VOICE_MODES
from ..telegram.settings import AgentSettingsError
from . import auth
from .assets import (
    ASSET_MANIFEST,
    ASSET_PREFIX,
    VERSIONED_ASSET_PREFIX,
    get_asset,
)
from .screens import SCREENS, Screens, clean
from .tasks import RunError

PATH = "/app"
API_PATH = "/app/api"
ASSET_PATH = ASSET_PREFIX
MAX_BODY = 32 * 1024
_STATIC = Path(__file__).with_name("static")
_FIVE_YEARS = 5 * 365 * 86400


_OFF_LOG = "miniapp is off: TELEGRAM_MINIAPP_URL must be https://HOST or https://HOST/app"
_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def app_url(settings) -> str:
    """The public HTTPS address of the Mini App, "" when it is switched off."""
    raw = str(getattr(settings, "telegram_miniapp_url", "") or "").strip()
    if not raw:
        return ""
    if any(
        ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F or ch == "\\"
        for ch in raw
    ):
        log(_OFF_LOG)
        return ""
    try:
        parts = urlsplit(raw)
        host = parts.hostname
        _ = parts.port
    except ValueError:
        log(_OFF_LOG)
        return ""
    if (
        parts.scheme != "https"
        or not parts.netloc
        or not host
        or parts.netloc.endswith(":")
        or "@" in parts.netloc
        or "?" in raw
        or "#" in raw
        or parts.path not in ("", "/", PATH, PATH + "/")
    ):
        log(_OFF_LOG)
        return ""
    return f"https://{parts.netloc}{PATH}"


class Refused(Exception):
    """A button that could not be run; ``key`` is a phrase the page knows."""

    def __init__(self, key: str = "failed", text: str = ""):
        super().__init__(text or key)
        self.key = key
        self.text = text


def _page() -> tuple[bytes, str]:
    html = (_STATIC / "index.html").read_text(encoding="utf-8")
    html = html.replace(ASSET_PREFIX, VERSIONED_ASSET_PREFIX)
    policy = (
        "default-src 'none'; "
        "script-src 'self' https://telegram.org; "
        "style-src 'self' 'unsafe-inline'; img-src data:; font-src 'self'; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; "
        "frame-ancestors https://web.telegram.org https://*.telegram.org"
    )
    return html.encode("utf-8"), policy


def _words(value, limit: int) -> str:
    text = " ".join(str(value or "").split())[:limit]
    if not text:
        raise Refused("empty")
    return text


def _block(value, limit: int) -> str:
    text = str(value if value is not None else "").strip()
    if not text:
        raise Refused("empty")
    return text[:limit]


def _flag(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    low = str(value if value is not None else "").strip().lower()
    if low in ("true", "1", "on", "yes"):
        return True
    if low in ("false", "0", "off", "no"):
        return False
    raise Refused("bad_value")


def _number(value) -> int:
    if isinstance(value, bool):
        raise Refused("gone")
    try:
        return int(value)
    except (TypeError, ValueError):
        raise Refused("gone") from None


def _clean_list(values, limit: int = 20, width: int = 120) -> list:
    if not isinstance(values, (list, tuple)):
        return []
    result = []
    for item in values[:limit]:
        if isinstance(item, str) and item.strip():
            result.append(clean(item, width))
    return result


class MiniApp:
    def __init__(self, router, settings, token: str, *, tasks=None, clock=time.time):
        self.router = router
        self.settings = settings
        self.token = token
        self.tasks = tasks
        self.url = app_url(settings)
        self.screens = Screens(router)
        self.clock = clock
        self.html, self.policy = _page()

    # -- who may come in ---------------------------------------------------

    def owners(self) -> set[str]:
        """Positive numeric Telegram user ids allowed to open the Mini App."""
        raw = str(
            getattr(self.settings, "telegram_owner_user_ids", "") or ""
        ).strip()
        if raw:
            found = set()
            for entry in raw.split(","):
                text = entry.strip()
                if text.startswith("tg:"):
                    text = text[3:].strip()
                if text.isascii() and text.isdigit() and int(text) > 0:
                    found.add(str(int(text)))
            return found
        # Legacy fallback: only an explicit positive private default chat.
        default = str(getattr(self.settings, "telegram_chat_id", "") or "").strip()
        if default.isascii() and default.isdigit() and int(default) > 0:
            return {str(int(default))}
        return set()

    def _context(self, user: dict) -> TelegramContext:
        number = str(user["id"])
        ctx = TelegramContext(
            kind="webapp",
            chat_id=number,
            chat_type="private",
            user_id=number,
            username=str(user.get("username") or ""),
            sender_name=str(user.get("first_name") or ""),
            language_code=str(user.get("language_code") or ""),
        )
        self.router._prepare(ctx)
        # The signature and the owner list are the proof, whatever the chat record says.
        ctx.role = "owner"
        return ctx

    # -- the endpoint ------------------------------------------------------

    def handle(self, raw: bytes) -> tuple[int, dict]:
        """``{"init", "screen", "verb"?, "args"?}`` -> the screen to draw."""
        try:
            request = json.loads(raw or b"{}")
            if not isinstance(request, dict):
                raise ValueError
        except ValueError:
            return 400, {"error": "bad_request"}
        try:
            user = auth.validate(request.get("init"), self.token, now=self.clock())
        except auth.AuthError as exc:
            log("miniapp refused", exc.reason)
            return 401, {"error": "expired" if exc.reason == "expired" else "auth"}
        if str(user["id"]) not in self.owners():
            log("miniapp refused", "not_owner")
            return 403, {"error": "owner"}
        screen = request.get("screen")
        if screen not in SCREENS:
            screen = "today"
        try:
            ctx = self._context(user)
            language = self.router._lang(ctx)
            answer = {"screen": screen, "lang": language, "name": clean(ctx.sender_name, 40)}
            verb = str(request.get("verb") or "")
            if verb:
                args = request.get("args")
                if not verb.startswith("run.") and not isinstance(args, dict):
                    args = {}
                answer.update(self._run(ctx, verb, args))
            answer["data"] = self.screens.build(screen, ctx, language)
        except Exception as exc:
            log("miniapp failed", screen, type(exc).__name__)
            return 500, {"error": "failed"}
        return 200, answer

    def _run(self, ctx, verb: str, args: dict) -> dict:
        area, _, name = verb.partition(".")
        handler = getattr(self, f"_do_{area}", None)
        try:
            if handler is None:
                raise Refused("stale")
            result = handler(ctx, name, args) or {}
        except Refused as exc:
            return {"ok": False, "say": exc.key, "text": clean(exc.text, 300)}
        except RunError as exc:
            return {"ok": False, "say": exc.code, "code": exc.code}
        except (GoalError, ConfigError, ExtensionError, NodeError, AgentSettingsError) as exc:
            # Refusals from the management services are written for the person.
            return {"ok": False, "say": "failed", "text": clean(str(exc), 300)}
        except Exception as exc:
            log("miniapp button failed", area, type(exc).__name__)
            return {"ok": False, "say": "failed", "text": ""}
        self.router._audit("miniapp_button", ctx, summary=f"miniapp {verb}")
        return {"ok": True, **result}

    # -- buttons -------------------------------------------------------------

    def _do_run(self, ctx, name, args):
        if not isinstance(args, dict):
            raise Refused("bad_request")
        service = self.tasks
        if service is None:
            if name == "options" and not args:
                return {
                    "available": False,
                    "working_dir": "",
                    "agents": [],
                    "models": [],
                    "targets": [],
                    "auto_model": None,
                }
            raise Refused("unavailable")
        owner = ctx.user_key
        if name == "options" and not args:
            return service.options(owner)
        if name == "prepare":
            return service.prepare(owner, args)
        if name == "browse" and set(args) == {"target", "path"}:
            return service.browse(owner, args)
        if name == "confirm" and set(args) == {"token"}:
            return service.confirm(owner, args["token"])
        if name == "get" and set(args) == {"id"}:
            return service.get(owner, args["id"])
        if name == "retry" and set(args) == {"id"}:
            return service.retry_preview(owner, args["id"])
        if name == "cancel" and set(args) == {"id"}:
            return service.cancel(owner, args["id"])
        raise Refused("bad_request")

    def _store(self):
        store = self.router.personal_store
        if store is None:
            raise Refused("off")
        return store

    def _do_task(self, ctx, name, args):
        store, uid = self._store(), self.router._uid(ctx)
        if name == "add":
            store.add_todo(uid, _words(args.get("text"), 500))
            return {"say": "added"}
        run = {
            "done": store.complete_todo_by_id,
            "reopen": store.reopen_todo_by_id,
            "delete": store.remove_todo_by_id,
        }.get(name)
        if run is None or not run(uid, _number(args.get("id"))):
            raise Refused("gone")
        return {}

    def _do_reminder(self, ctx, name, args):
        router = self.router
        store, uid = self._store(), router._uid(ctx)
        if name == "add":
            return self._add_reminder(ctx, store, uid, args)
        number = _number(args.get("id"))
        if name == "snooze":
            if not store.postpone_reminder(uid, number, self.clock() + 3600):
                raise Refused("gone")
            return {"say": "snoozed"}
        if name == "delete" and store.remove_reminder(uid, reminder_id=number):
            return {}
        raise Refused("gone")

    def _add_reminder(self, ctx, store, uid, args):
        text = _words(args.get("text"), 500)
        now = self.clock()
        at = args.get("at")
        if at is not None:
            if isinstance(at, bool) or not isinstance(at, (int, float)) or not now < at < now + _FIVE_YEARS:
                raise Refused("past")
            store.add_reminder(uid, text, "once", float(at))
            return {"say": "added"}
        zone = self.router._tz_name(ctx)
        parsed = parse_reminder(text, now, zone) or parse_reminder("напомни " + text, now, zone)
        if parsed is None:
            raise Refused("no_time")
        store.add_reminder(
            uid,
            parsed.text,
            parsed.kind,
            parsed.run_at,
            time_of_day=parsed.time_of_day,
            weekdays=parsed.weekdays,
            action_kind=parsed.action_kind,
        )
        return {"say": "added"}

    def _goals(self, ctx):
        console = self.router.console
        if console is None or console.goals is None or not self.router.manages(ctx):
            raise Refused("off")
        return console.goals

    @staticmethod
    def _hhmm(value, *, allow_empty=True) -> str:
        text = str(value or "").strip()
        if not text:
            if allow_empty:
                return ""
            raise Refused("bad_value")
        if not _HHMM_RE.match(text):
            raise Refused("bad_value")
        return text

    @staticmethod
    def _priority(value) -> int:
        if isinstance(value, bool):
            raise Refused("bad_value")
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise Refused("bad_value") from None
        if number not in (1, 2, 3):
            raise Refused("bad_value")
        return number

    @staticmethod
    def _criteria(value) -> list:
        if isinstance(value, str):
            parts = re.split(r"[\n;]+", value)
        elif isinstance(value, (list, tuple)):
            if not all(isinstance(item, str) for item in value):
                raise Refused("bad_value")
            parts = list(value)
        else:
            raise Refused("bad_value")
        return [item.strip()[:200] for item in parts if item.strip()][:8]

    def _do_note(self, ctx, name, args):
        store, uid = self._store(), self.router._uid(ctx)
        if name == "add":
            text = _block(args.get("text"), 4000)
            ident = store.add_note(uid, text)
            return {"say": "added", "id": ident}
        if name == "edit":
            number = _number(args.get("id"))
            text = _block(args.get("text"), 4000)
            if not store.update_note(uid, number, text):
                raise Refused("gone")
            return {"say": "saved"}
        if name == "delete":
            if not store.remove_note_by_id(uid, _number(args.get("id"))):
                raise Refused("gone")
            return {"say": "saved"}
        raise Refused("stale")

    def _do_calendar(self, ctx, name, args):
        store, uid = self._store(), self.router._uid(ctx)
        if name == "add":
            now = float(self.router._now())
            zone = self.router._tz_name(ctx)
            if str(args.get("text") or "").strip():
                text = _words(args.get("text"), 500)
                event = parse_event(text, now, zone)
                if event is None:
                    event = parse_event("добавь встречу " + text, now, zone)
                if event is None:
                    raise Refused("no_event")
                ident = store.add_event(
                    uid, event["title"], event["start_at"], event.get("end_at")
                )
            else:
                title = _words(args.get("title"), 200)
                raw = args.get("start_at")
                if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                    raise Refused("bad_value")
                start_at = float(raw)
                if (
                    not math.isfinite(start_at)
                    or not now - 86400 < start_at < now + _FIVE_YEARS
                ):
                    raise Refused("past")
                end_at = args.get("end_at")
                if end_at is not None:
                    if isinstance(end_at, bool) or not isinstance(end_at, (int, float)):
                        raise Refused("bad_value")
                    end_at = float(end_at)
                    if not math.isfinite(end_at) or end_at <= start_at:
                        raise Refused("bad_value")
                ident = store.add_event(uid, title, start_at, end_at)
            return {"say": "added", "id": ident}
        if name == "delete":
            if not store.remove_event_by_id(uid, _number(args.get("id"))):
                raise Refused("gone")
            return {"say": "saved"}
        raise Refused("stale")

    def _do_goal(self, ctx, name, args):
        goals, user = self._goals(ctx), ctx.user_key
        if name == "add":
            raw_title = args.get("text") if "text" in args else args.get("title")
            title = _words(raw_title, 200)
            extra = {}
            if "description" in args:
                raw = str(args.get("description") or "").strip()
                if raw:
                    extra["description"] = raw[:2000]
            if "criteria" in args:
                extra["criteria"] = self._criteria(args.get("criteria"))
            if "priority" in args:
                extra["priority"] = self._priority(args.get("priority"))
            if "deadline" in args:
                deadline = str(args.get("deadline") or "").strip()
                if deadline:
                    extra["deadline"] = deadline
            goals.create(user, title, **extra)
            return {"say": "goal_added"}
        if name == "update":
            number = _number(args.get("id"))
            changes = {}
            if "title" in args:
                changes["title"] = _words(args.get("title"), 200)
            if "description" in args:
                raw = str(args.get("description") or "").strip()
                if raw:
                    changes["description"] = raw[:2000]
            if "priority" in args:
                changes["priority"] = self._priority(args.get("priority"))
            if "deadline" in args:
                deadline = str(args.get("deadline") or "").strip()
                if deadline:
                    changes["deadline"] = deadline
            if "criteria" in args:
                changes["criteria"] = self._criteria(args.get("criteria"))
            if "autonomy" in args:
                auto = str(args.get("autonomy") or "").strip().lower()
                if auto == "default":
                    auto = ""
                if auto and auto not in AUTONOMY_LEVELS:
                    raise Refused("bad_value")
                changes["autonomy"] = auto
            if "direction" in args:
                changes["direction"] = _words(args.get("direction"), 1500)
            if not changes:
                raise Refused("bad_request")
            goals.update(number, user, **changes)
            return {"say": "saved"}
        action = {"pause": "pause", "resume": "resume", "done": "complete", "cancel": "cancel"}.get(name)
        if action is None:
            raise Refused("stale")
        goals.set_status(_number(args.get("id")), action, user)
        return {"say": "saved"}

    def _do_step(self, ctx, name, args):
        goals, user = self._goals(ctx), ctx.user_key
        number = _number(args.get("id"))
        if name in ("ok", "no"):
            goals.approve(number, name == "ok", user)
        elif name == "answer":
            goals.answer(number, _words(args.get("text"), 1500), user)
        elif name == "skip":
            goals.skip(number, user)
        else:
            raise Refused("stale")
        return {"say": "saved"}

    def _do_job(self, ctx, name, args):
        router = self.router
        jobs = router.jobs
        if jobs is None:
            raise Refused("off")
        number = _number(args.get("id"))
        if name not in ("show", "retry", "drop"):
            raise Refused("stale")
        # Telegram's job buttons share the owner's scope; the Mini App only
        # trusts the exact Telegram user that signed this request.
        finder = getattr(jobs, "get", None)
        if not callable(finder):
            raise Refused("gone")
        try:
            job = finder(number, user_id=ctx.user_key)
        except Exception:
            raise Refused("gone") from None
        if (
            not isinstance(job, dict)
            or str(job.get("user_id") or "") != str(ctx.user_key)
        ):
            raise Refused("gone")
        if name == "show":
            text = str(jobs.format_result(number, ctx.user_key) or "")
            session_id = str(job.get("session_id") or "").strip()
            if session_id:
                normalized = " ".join(session_id.split())
                candidates = {session_id, normalized}
                if len(normalized) > 20:
                    candidates.add(normalized[:19].rstrip() + "…")
                for secret in sorted(candidates, key=len, reverse=True):
                    if secret:
                        text = text.replace(secret, "[REDACTED]")
            text = redact_text(text)
            import re

            text = re.sub(r"\bses_[A-Za-z0-9_-]+", "[REDACTED]", text)
            # Line breaks matter in a result, so it is masked but not squeezed.
            return {"result": text[:6000]}
        reply = router._job_button(ctx, [name, str(number), "w"])
        if reply is not None and reply.show_alert:
            raise Refused("failed", reply.toast)
        return {"say": "sent" if name == "retry" else "saved"}

    def _do_sessions(self, ctx, name, args):
        if name != "stop":
            raise Refused("stale")
        self.router._stop_all_sessions(ctx)
        return {"say": "stopping"}

    def _do_speaker(self, ctx, name, args):
        router = self.router
        if not router._speaker_ready():
            raise Refused("speaker_off")
        if name == "key":
            phrase = SPEAKER_COMMANDS.get(str(args.get("key") or ""))
            if not phrase:
                raise Refused("stale")
            sent = router.speaker.command(phrase)
        elif name == "command":
            sent = router.speaker.command(_words(args.get("text"), 100))
        elif name == "say":
            sent = router.speaker.tts(_words(args.get("text"), 900))
        else:
            raise Refused("stale")
        if not sent:
            raise Refused("speaker_failed")
        return {"say": "speaker_sent"}

    def _do_weather(self, ctx, name, args):
        router = self.router
        if name != "city" or router.weather is None or router.store is None:
            raise Refused("off")
        city = _words(args.get("text"), 60)
        if router.weather.forecast(city, router._lang(ctx)) is None:
            raise Refused("no_city")
        router.store.set_setting("chat", str(ctx.chat_id), "", "weather_city", city)
        return {"say": "saved"}

    def _do_watch(self, ctx, name, args):
        router = self.router
        watch = router._watch()
        if watch is None or not watch.enabled or not router._owns_watch(ctx):
            raise Refused("off")
        if name == "now":
            router._check_now(ctx, router._lang(ctx))
            return {"say": "checking"}
        if name not in ("pause", "resume"):
            raise Refused("stale")
        watch.set_paused(name == "pause")
        return {"say": "saved"}

    def _do_memory(self, ctx, name, args):
        store, uid = self.router.memory_store, self.router._uid(ctx)
        if store is None:
            raise Refused("off")
        if name == "add":
            store.add_fact(uid, _words(args.get("text"), 500))
            return {"say": "remembered"}
        if name == "delete" and store.delete_fact(uid, _number(args.get("id"))):
            return {}
        raise Refused("gone")

    def _do_settings(self, ctx, name, args):
        router = self.router
        value = str(args.get("value") or "")
        if name == "voice" and value in VOICE_MODES:
            applied = router._apply_voice(ctx, value)
            if str(getattr(applied, "_result", "")) == "denied":
                raise Refused("failed", applied.text)
        elif name == "style" and value in STYLES:
            router._apply_style(ctx, value)
        elif name == "keyboard" and value in ("on", "off"):
            if not router._set_keyboard(ctx, value == "on"):
                raise Refused("failed")
        elif name == "new":
            router._settings_button(ctx, ["new"])
            return {"say": "new_chat"}
        else:
            raise Refused("stale")
        return {"say": "saved"}

    def _do_agents(self, ctx, name, args):
        if name not in ("set", "reset"):
            raise Refused("stale")
        router = self.router
        service = getattr(router, "agent_settings", None)
        if service is None or getattr(router, "store", None) is None:
            raise Refused("off")
        key = str(args.get("key") or "").strip().lower()
        if key not in ("agent", "agent_model", "direct_model"):
            raise Refused("bad_value")
        scope = str(args.get("scope") or "chat").strip().lower()
        if scope not in ("chat", "channel", "user"):
            raise Refused("bad_value")
        surface = str(args.get("surface") or router._surface(ctx))
        if surface not in SURFACES:
            raise Refused("bad_value")
        chat_id = str(getattr(ctx, "chat_id", "") or "")
        uid = router._uid(ctx)
        if name == "set":
            raw = str(args.get("value") or "").strip()
            if not raw:
                raise Refused("empty")
            if key == "agent":
                value = service.validate_agent(raw)
            elif key == "agent_model":
                value = service.validate_agent_model(raw).key
            else:
                value = service.validate_direct_model(raw).key
            saved = service.set_setting(
                key,
                value,
                surface=surface,
                chat_id=chat_id,
                user_id=uid,
                scope=scope,
                updated_by=ctx.user_key,
            )
            applied = {}
            state = self._router_state(ctx)
            if state is not None:
                try:
                    applied = service.apply_to_session(state, key, saved)
                except Exception as exc:
                    log("miniapp agent apply failed", type(exc).__name__)
            return {"say": "saved", "applied": bool(applied.get("applied")),
                    "deferred": bool(applied.get("deferred")),
                    "rotated": bool(applied.get("rotated"))}
        service.reset_setting(
            key,
            surface=surface,
            chat_id=chat_id,
            user_id=uid,
            scope=scope,
        )
        if key == "agent":
            state = self._router_state(ctx)
            if state is not None and not bool(getattr(state, "busy", False)):
                try:
                    state.drop_session(delete=True)
                except Exception:
                    pass
        return {"say": "saved"}

    def _router_state(self, ctx):
        getter = getattr(self.router, "_state", None)
        if not callable(getter):
            return None
        try:
            return getter(ctx)
        except Exception as exc:
            log("miniapp state read failed", type(exc).__name__)
            return None

    def _do_matrix(self, ctx, name, args):
        console = getattr(self.router, "console", None)
        if console is None:
            raise Refused("off")
        manages = getattr(self.router, "manages", None)
        if callable(manages):
            try:
                if not manages(ctx):
                    raise Refused("off")
            except Refused:
                raise
            except Exception:
                raise Refused("off") from None
        config = getattr(console, "config", None)
        hub = getattr(console, "hub", None)
        if config is None:
            raise Refused("off")
        actor = ctx.user_key
        if name in ("role.set", "role.reset"):
            if hub is None:
                raise Refused("off")
            role = str(args.get("role") or "").strip()
            if role not in ROLES:
                raise ConfigError("роль: " + ", ".join(ROLES))
            if name == "role.reset":
                config.reset_role(role, actor=actor)
                return {"say": "saved"}
            if not any(k in args for k in ("model", "effort", "fallback", "max_tokens")):
                raise Refused("bad_request")
            changes = {}
            if "model" in args:
                model = str(args.get("model") or "").strip()
                if model:
                    head = model.split("/", 1)[0]
                    if "/" in model and head not in hub.providers():
                        raise ConfigError(
                            f"нет провайдера «{head}»; без провайдера это OpenCode Go"
                        )
                changes["model"] = model
            if "effort" in args:
                changes["effort"] = str(args.get("effort") or "").strip()
            if "fallback" in args:
                raw = args.get("fallback")
                if isinstance(raw, str):
                    chain = [] if raw.strip() in ("", "-") else [
                        part.strip() for part in raw.split(",") if part.strip()
                    ]
                elif isinstance(raw, (list, tuple)):
                    if not all(isinstance(item, str) for item in raw):
                        raise Refused("bad_value")
                    chain = [part.strip() for part in raw if part.strip()]
                else:
                    raise Refused("bad_value")
                if len(chain) > 10 or any(len(item) > 200 for item in chain):
                    raise Refused("bad_value")
                changes["fallback"] = chain
            if "max_tokens" in args:
                raw = args.get("max_tokens")
                if raw in ("", None, 0):
                    changes["max_tokens"] = 0
                else:
                    if isinstance(raw, bool):
                        raise Refused("bad_value")
                    try:
                        number = int(raw)
                    except (TypeError, ValueError):
                        raise Refused("bad_value") from None
                    if number <= 0 or number > 2_000_000:
                        raise Refused("bad_value")
                    changes["max_tokens"] = number
            config.set_role(role, **changes, actor=actor)
            ready = None
            try:
                ready = bool(hub.available(role))
            except Exception:
                ready = None
            return {"say": "saved", "ready": ready}
        if name == "paid":
            raw = args.get("enabled") if "enabled" in args else args.get("value")
            enabled = _flag(raw)
            config.set("models.allow_paid_fallback", enabled, actor=actor)
            return {"say": "saved"}
        if name in ("provider.toggle", "provider.billing"):
            if hub is None:
                raise Refused("off")
            ident = str(args.get("id") or "").strip()
            if ident not in hub.providers():
                raise ConfigError(f"нет провайдера «{ident}»")
            if name == "provider.toggle":
                enabled = _flag(args.get("enabled"))
                config.set_provider(ident, {"enabled": enabled}, actor=actor)
            else:
                billing = str(args.get("billing") or "").strip()
                if billing not in BILLINGS:
                    raise ConfigError("billing: " + ", ".join(BILLINGS))
                config.set_provider(ident, {"billing": billing}, actor=actor)
            return {"say": "saved"}
        raise Refused("stale")

    def _do_autonomy(self, ctx, name, args):
        console = getattr(self.router, "console", None)
        if console is None:
            raise Refused("off")
        manages = getattr(self.router, "manages", None)
        if callable(manages):
            try:
                if not manages(ctx):
                    raise Refused("off")
            except Refused:
                raise
            except Exception:
                raise Refused("off") from None
        config = getattr(console, "config", None)
        if config is None:
            raise Refused("off")
        actor = ctx.user_key
        if name == "level":
            level = str(args.get("level") or "").strip().lower()
            if level not in AUTONOMY_LEVELS:
                raise ConfigError("уровень: " + ", ".join(AUTONOMY_LEVELS))
            config.set_autonomy(level, actor=actor)
            return {"say": "saved"}
        if name == "limit":
            limit = str(args.get("name") or "").strip()
            if limit not in LIMIT_DEFAULTS:
                raise ConfigError("лимиты: " + ", ".join(LIMIT_DEFAULTS))
            raw = args.get("value")
            if isinstance(raw, bool) or raw is None or raw == "":
                raise Refused("bad_value")
            config.set_limit(limit, raw, actor=actor)
            return {"say": "saved"}
        if name == "executor":
            value = str(args.get("value") or args.get("executor") or "").strip()
            kind, sep, target = value.partition(":")
            if kind not in ("opencode", "node", "ext") or (
                kind == "opencode" and sep
            ) or (kind != "opencode" and not target):
                raise ConfigError("opencode, node:ИМЯ или ext:ИМЯ")
            if kind == "node":
                nodes = getattr(console, "nodes", None)
                if nodes is not None:
                    names = {getattr(node, "name", "") for node in nodes.nodes()}
                    if target not in names:
                        raise ConfigError(f"нет устройства «{target}»")
            if kind == "ext":
                extensions = getattr(console, "extensions", None)
                if extensions is not None:
                    ids = {str(row.get("id") or "") for row in extensions.describe()}
                    if target not in ids:
                        raise ConfigError(f"нет расширения «{target}»")
            config.set("executor", value, actor=actor)
            return {"say": "saved"}
        raise Refused("stale")

    def _do_nodes(self, ctx, name, args):
        console = getattr(self.router, "console", None)
        if console is None:
            raise Refused("off")
        manages = getattr(self.router, "manages", None)
        if callable(manages):
            try:
                if not manages(ctx):
                    raise Refused("off")
            except Refused:
                raise
            except Exception:
                raise Refused("off") from None
        nodes = getattr(console, "nodes", None)
        if nodes is None:
            raise Refused("off")
        if name == "pair":
            code = nodes.create_pairing()
            return {
                "code": clean(code, 40),
                "server": clean(getattr(console, "server_url", ""), 300),
            }
        if name in ("approve", "remove", "allow", "deny"):
            target = _words(args.get("name"), 60)
            if name == "approve":
                granted = nodes.approve(target)
                return {"say": "saved", "granted": _clean_list(list(granted or []), 40, 80)}
            if name == "remove":
                nodes.remove(target)
                return {"say": "saved"}
            capability = _words(args.get("capability"), 80)
            allowed = nodes.allow(target, capability, name == "allow")
            return {"say": "saved", "allowed": _clean_list(list(allowed or []), 40, 80)}
        if name == "cancel":
            if not nodes.cancel(_number(args.get("id"))):
                raise Refused("gone")
            return {"say": "saved"}
        raise Refused("stale")

    def _do_ext(self, ctx, name, args):
        console = getattr(self.router, "console", None)
        if console is None:
            raise Refused("off")
        manages = getattr(self.router, "manages", None)
        if callable(manages):
            try:
                if not manages(ctx):
                    raise Refused("off")
            except Refused:
                raise
            except Exception:
                raise Refused("off") from None
        extensions = getattr(console, "extensions", None)
        if extensions is None:
            raise Refused("off")
        ident = str(args.get("id") or "").strip()
        if not ident or len(ident) > 64:
            raise Refused("bad_value")
        if name == "enable":
            fingerprint = str(args.get("fingerprint") or "").strip()
            if not fingerprint:
                raise Refused("bad_value")
            manifest, _folder = extensions.get(ident)
            if manifest.fingerprint() != fingerprint:
                raise Refused("ext_changed")
            extensions.enable(ident, actor=ctx.user_key, expected_fingerprint=fingerprint)
            return {"say": "saved"}
        if name == "disable":
            extensions.get(ident)
            extensions.disable(ident, actor=ctx.user_key)
            return {"say": "saved"}
        if name == "check":
            return {"result": clean(extensions.check(ident), 2000)}
        raise Refused("stale")

    def _do_pref(self, ctx, name, args):
        if name != "set":
            raise Refused("stale")
        router = self.router
        service = getattr(router, "preferences", None)
        if service is None or not getattr(service, "enabled", False):
            raise Refused("off")
        key = str(args.get("key") or "").strip().lower()
        if key == "response_style":
            value = str(args.get("value") or "").strip().lower()
            if value not in RESPONSE_STYLES:
                raise Refused("bad_value")
            apply_style = getattr(router, "_apply_style", None)
            if callable(apply_style):
                applied = apply_style(ctx, value)
                if str(getattr(applied, "_result", "")) == "denied":
                    raise Refused("failed", str(getattr(applied, "text", "") or ""))
            else:
                service.update(ctx.user_key, response_style=value)
            return {"say": "saved"}
        if key in ("avoid_tech", "prefer_telegram", "quiet"):
            value = _flag(args.get("value"))
            service.update(ctx.user_key, **{key: value})
            return {"say": "saved"}
        if key == "quiet_hours":
            start = self._hhmm(args.get("start"))
            end = self._hhmm(args.get("end"))
            if bool(start) != bool(end):
                raise Refused("bad_value")
            service.update(ctx.user_key, quiet_start=start, quiet_end=end)
            return {"say": "saved"}
        if key in ("quiet_start", "quiet_end"):
            value = self._hhmm(args.get("value"))
            service.update(ctx.user_key, **{key: value})
            return {"say": "saved"}
        if key == "timezone":
            raw = str(args.get("value") or "").strip()
            if raw:
                canonical = canonical_timezone_name(raw)
                if not canonical:
                    raise Refused("bad_value")
                raw = canonical
            service.update(ctx.user_key, timezone=raw)
            return {"say": "saved"}
        raise Refused("stale")

    def _do_notify(self, ctx, name, args):
        router = self.router
        store = getattr(router, "store", None)
        chat_id = str(getattr(ctx, "chat_id", "") or "")
        if store is None or not chat_id:
            raise Refused("off")
        if name == "set":
            enabled = _flag(args.get("enabled"))
            store.set_notifications_enabled(chat_id, enabled)
            service = getattr(router, "agent_settings", None)
            if service is not None:
                try:
                    service.set_setting(
                        "notify",
                        "1" if enabled else "0",
                        surface=router._surface(ctx),
                        chat_id=chat_id,
                        user_id=router._uid(ctx),
                        scope="chat",
                        updated_by=ctx.user_key,
                    )
                except Exception as exc:
                    log("miniapp notify setting failed", type(exc).__name__)
            self._router_state(ctx)
            return {"say": "saved"}
        if name == "quiet":
            start = self._hhmm(args.get("start"))
            end = self._hhmm(args.get("end"))
            if bool(start) != bool(end):
                raise Refused("bad_value")
            store.set_quiet_hours(chat_id, start, end)
            return {"say": "saved"}
        raise Refused("stale")

    def _do_profile(self, ctx, name, args):
        router = self.router
        identity = getattr(router, "identity", None)
        if identity is None or not getattr(identity, "enabled", True):
            raise Refused("off")
        if name == "link":
            code = str(args.get("code") or "").strip()
            if not code:
                created = identity.create_code(ctx.user_key, channel="telegram")
                if not created:
                    raise Refused("off")
                bot = str(
                    getattr(
                        getattr(router, "settings", None),
                        "telegram_bot_username",
                        "",
                    )
                    or ""
                ).lstrip("@")
                url = f"https://t.me/{bot}?start=link_{created}" if bot else ""
                return {
                    "code": clean(created, 20),
                    "url": clean(url, 300),
                }
            digits = "".join(ch for ch in code if ch.isdigit())
            if not digits:
                raise Refused("bad_value")
            result = identity.link_identity(
                ctx.user_key, digits, channel="telegram"
            )
            if not getattr(result, "ok", False):
                raise Refused(
                    "failed", str(getattr(result, "message", "") or "")
                )
            canonical = str(getattr(result, "canonical_id", "") or "")
            if canonical:
                try:
                    ctx.canonical_user_id = canonical
                except Exception:
                    pass
            return {"say": "profile_linked"}
        if name == "unlink":
            unlinked = bool(identity.unlink(ctx.user_key, channel="telegram"))
            if not unlinked:
                raise Refused("failed", "Профиль не был привязан.")
            return {"say": "saved"}
        raise Refused("stale")
