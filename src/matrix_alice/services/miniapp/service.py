"""The Mini App's server side: the page, and one endpoint behind it.

Every call carries Telegram's signed launch data and only the bot's owner is
answered. Buttons run the same router and store methods as the chat buttons.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import urlsplit

from ...core.telegram.models import TelegramContext
from ...observability import log
from . import auth
from .assets import (
    ASSET_MANIFEST,
    ASSET_PREFIX,
    VERSIONED_ASSET_PREFIX,
    get_asset,
)
from .operations import OwnerOperations
from .screens import SCREENS, clean

PATH = "/app"
API_PATH = "/app/api"
ASSET_PATH = ASSET_PREFIX
MAX_BODY = 32 * 1024
_STATIC = Path(__file__).with_name("static")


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


class MiniApp(OwnerOperations):
    def __init__(self, router, settings, token: str, *, tasks=None, clock=time.time):
        super().__init__(router, settings, tasks=tasks, clock=clock)
        self.token = token
        self.url = app_url(settings)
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
