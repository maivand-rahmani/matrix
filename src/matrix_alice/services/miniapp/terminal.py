"""Local owner adapter for the application operations used by the Mini App."""

from __future__ import annotations

from ...core.telegram import parse_command, strip_html
from ...core.telegram.models import TelegramContext
from ...observability import log
from ..control.catalog import OPERATIONS, TEXT_COMMANDS
from .operations import OwnerOperations, Refused
from .screens import SCREENS


class TerminalContext(TelegramContext):
    @property
    def user_key(self) -> str:
        return super().user_key if self.user_id != "cli" else "cli"


class TerminalControl(OwnerOperations):
    def __init__(self, router, settings, *, owner, tasks=None, watch=None):
        super().__init__(router, settings, tasks=tasks)
        self.owner = owner
        self.watch = watch

    def _context(self):
        owner = self.owner()
        _, _, chat_id = owner.partition("tg:")
        identity = chat_id or "cli"
        ctx = TerminalContext(
            kind="cli", chat_id=identity, user_id=identity, role="owner",
            language_code="en", canonical_user_id=owner,
        )
        if chat_id and self.router.identity is not None:
            canonical = self.router.identity.resolve(owner, channel="telegram")
            ctx.canonical_user_id = canonical or owner
        return ctx

    def _audit_action(self, ctx, verb):
        if self.router.audit is not None:
            try:
                self.router.audit.record(
                    "cli_action", user_id=ctx.user_key, channel="cli", summary=f"cli {verb}",
                )
            except Exception as exc:
                log("cli audit failed", type(exc).__name__)

    def _do_watch(self, ctx, name, args):
        watch = self.watch
        if watch is None or not watch.enabled or watch.user_id() != ctx.user_key:
            raise Refused("off")
        if name == "now":
            result = watch.check(asked=True, language=self.router._lang(ctx))
            if result is None:
                raise Refused("watch_busy")
            if result:
                watch.brain.note(ctx.user_key, result)
            return {"result": result}
        watch.set_paused(name == "pause")
        return {"say": "saved"}

    def _text_command(self, name, words):
        if name not in TEXT_COMMANDS or not isinstance(words, list):
            return 400, {"error": "unknown_command"}
        if not all(isinstance(word, str) for word in words):
            return 400, {"error": "bad_request"}
        command = parse_command(" ".join((f"/{name}", *words)))
        ctx = self._context()
        reply = self.router._dispatch_command(ctx, command, render_usage=False)
        text = strip_html(reply.text) if reply.parse_mode == "HTML" else reply.text
        result = {"text": text}
        if reply.files:
            result["files"] = [
                {"filename": file.filename, "text": file.content.decode("utf-8")}
                for file in reply.files
            ]
        ok = getattr(reply, "_result", "") not in ("denied", "error")
        self._audit_action(ctx, f"command.{name}")
        return (200 if ok else 422), result

    def run(self, data: dict) -> tuple[int, dict]:
        verb = data.get("verb")
        args = data.get("args", {})
        if not isinstance(verb, str) or not isinstance(args, dict):
            return 400, {"error": "bad_request"}
        if verb == "command":
            return self._text_command(args.get("name"), args.get("words", []))
        if verb == "screen":
            screen = args.get("name")
            if screen not in SCREENS:
                return 400, {"error": "unknown_screen"}
            ctx = self._context()
            return 200, self.screens.build(screen, ctx, self.router._lang(ctx))
        area, _, name = verb.partition(".")
        if name not in OPERATIONS.get(area, ()):
            return 400, {"error": "unknown_action"}
        if area == "profile" and not self.owner().startswith("tg:"):
            return 400, {"error": "telegram_profile_required"}
        result = self._run(self._context(), verb, args)
        return (200 if result["ok"] else 422), result
