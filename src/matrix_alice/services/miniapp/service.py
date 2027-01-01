"""The Mini App's server side: the page, and one endpoint behind it.

Every call carries Telegram's signed launch data and only the bot's owner is
answered. Buttons run the same router and store methods as the chat buttons.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import urlsplit

from ...core.planning import parse_reminder
from ...core.safety.redaction import redact_text
from ...core.telegram.models import TelegramContext
from ...observability import log
from ..goals import GoalError
from ..telegram.panels import SPEAKER_COMMANDS, STYLES, VOICE_MODES
from . import auth
from .assets import ASSET_MANIFEST, ASSET_PREFIX, get_asset
from .screens import SCREENS, Screens, clean
from .tasks import RunError

PATH = "/app"
API_PATH = "/app/api"
ASSET_PATH = ASSET_PREFIX
MAX_BODY = 32 * 1024
_STATIC = Path(__file__).with_name("static")
_FIVE_YEARS = 5 * 365 * 86400


_OFF_LOG = "miniapp is off: TELEGRAM_MINIAPP_URL must be https://HOST or https://HOST/app"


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
    policy = (
        "default-src 'none'; "
        "script-src 'self' https://telegram.org; "
        "style-src 'self' 'unsafe-inline'; img-src data:; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; "
        "frame-ancestors https://web.telegram.org https://*.telegram.org"
    )
    return html.encode("utf-8"), policy


def _words(value, limit: int) -> str:
    text = " ".join(str(value or "").split())[:limit]
    if not text:
        raise Refused("empty")
    return text


def _number(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise Refused("gone") from None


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
        except Exception as exc:
            log("miniapp button failed", area, type(exc).__name__)
            # A goal's refusal is written for the person who pressed.
            text = str(exc) if isinstance(exc, GoalError) else ""
            return {"ok": False, "say": "failed", "text": clean(text, 300)}
        self.router._audit("miniapp_button", ctx, summary=f"miniapp {verb}")
        return {"ok": True, **result}

    # -- buttons -------------------------------------------------------------

    def _do_run(self, ctx, name, args):
        if not isinstance(args, dict):
            raise Refused("bad_request")
        service = self.tasks
        if service is None:
            if name == "options" and not args:
                return {"available": False, "agents": [], "models": []}
            raise Refused("unavailable")
        owner = ctx.user_key
        if name == "options" and not args:
            return service.options(owner)
        if name == "prepare":
            return service.prepare(owner, args)
        if name == "confirm" and set(args) == {"token"}:
            return service.confirm(owner, args["token"])
        if name == "get" and set(args) == {"id"}:
            return service.get(owner, args["id"])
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

    def _do_goal(self, ctx, name, args):
        goals, user = self._goals(ctx), ctx.user_key
        if name == "add":
            goals.create(user, _words(args.get("text"), 200))
            return {"say": "goal_added"}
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
