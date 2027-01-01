"""Telegram channel (bot API + Hermes fallback) and long-polling bridge."""

from __future__ import annotations

import shlex
import subprocess
import threading

from ...core.telegram.models import TelegramContext, TelegramReply
from ...integrations.telegram import (
    TelegramClient,
    inline_keyboard,
    read_telegram_chat_id,
    read_telegram_token,
)
from ...observability import log

STRUCTURED_ALLOWED_UPDATES = (
    "message",
    "callback_query",
    # Taps inside message widgets. Without it Telegram never sends them.
    "widget_query",
)


def _str_id(value) -> str:
    if value is None:
        return ""
    raw = str(value).strip()
    return raw


def _person_fields(sender) -> dict:
    sender = sender if isinstance(sender, dict) else {}
    first = str(sender.get("first_name") or "").strip()
    last = str(sender.get("last_name") or "").strip()
    return {
        "user_id": _str_id(sender.get("id")),
        "username": str(sender.get("username") or "").strip(),
        "sender_name": " ".join(part for part in (first, last) if part),
        "language_code": str(sender.get("language_code") or "").strip(),
    }


def _chat_fields(chat) -> dict:
    chat = chat if isinstance(chat, dict) else {}
    return {
        "chat_id": _str_id(chat.get("id")),
        "chat_type": str(chat.get("type") or "private").strip() or "private",
        "chat_title": str(chat.get("title") or "").strip(),
        "chat_username": str(chat.get("username") or "").strip(),
    }


def _int_or_none(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_update(update) -> TelegramContext | None:
    """Convert one raw Telegram Update into a normalized TelegramContext.

    Returns None for unsupported update types.  Text and caption values are
    treated as untrusted user data; nothing is interpreted here.
    """
    if not isinstance(update, dict):
        return None
    update_id = _int_or_none(update.get("update_id"))

    message = update.get("message")
    if isinstance(message, dict):
        chat = _chat_fields(message.get("chat"))
        if not chat["chat_id"]:
            return None
        person = _person_fields(message.get("from"))
        if not person["user_id"]:
            person["user_id"] = chat["chat_id"]
        text = message.get("text")
        caption = message.get("caption")
        ctx = TelegramContext(
            kind="message",
            chat_id=chat["chat_id"],
            chat_type=chat["chat_type"],
            chat_title=chat["chat_title"],
            chat_username=chat["chat_username"],
            user_id=person["user_id"],
            username=person["username"],
            sender_name=person["sender_name"],
            language_code=person["language_code"],
            message_id=_int_or_none(message.get("message_id")),
            thread_id=_int_or_none(message.get("message_thread_id")),
            text=text if isinstance(text, str) else "",
            caption=caption if isinstance(caption, str) else "",
            surface="telegram_text",
            update_id=update_id,
            reply_to_message=(
                message.get("reply_to_message")
                if isinstance(message.get("reply_to_message"), dict)
                else None
            ),
            voice=(
                message.get("voice")
                if isinstance(message.get("voice"), dict)
                else None
            ),
            photo=(
                message.get("photo")
                if isinstance(message.get("photo"), list)
                else None
            ),
            document=(
                message.get("document")
                if isinstance(message.get("document"), dict)
                else None
            ),
            raw_update=update,
        )
        return ctx

    query = update.get("widget_query")
    if isinstance(query, dict):
        chat = _chat_fields(query.get("chat"))
        person = _person_fields(query.get("from"))
        if not chat["chat_id"] or not person["user_id"]:
            return None
        data = query.get("data")
        return TelegramContext(
            kind="widget_query",
            chat_id=chat["chat_id"],
            chat_type=chat["chat_type"],
            user_id=person["user_id"],
            username=person["username"],
            sender_name=person["sender_name"],
            language_code=person["language_code"],
            message_id=_int_or_none(query.get("message_id")),
            surface="telegram_text",
            update_id=update_id,
            widget_query_id=str(query.get("id") or ""),
            widget_data=data if isinstance(data, str) else "",
            raw_update=update,
        )

    callback = update.get("callback_query")
    if isinstance(callback, dict):
        message = (
            callback.get("message")
            if isinstance(callback.get("message"), dict)
            else {}
        )
        chat = _chat_fields(message.get("chat"))
        person = _person_fields(callback.get("from"))
        if not chat["chat_id"]:
            chat = {
                "chat_id": person["user_id"],
                "chat_type": "private",
                "chat_title": "",
                "chat_username": "",
            }
        if not person["user_id"]:
            person["user_id"] = chat["chat_id"]
        if not chat["chat_id"]:
            return None
        data = callback.get("data")
        ctx = TelegramContext(
            kind="callback",
            chat_id=chat["chat_id"],
            chat_type=chat["chat_type"],
            chat_title=chat["chat_title"],
            chat_username=chat["chat_username"],
            user_id=person["user_id"],
            username=person["username"],
            sender_name=person["sender_name"],
            language_code=person["language_code"],
            message_id=_int_or_none(message.get("message_id")),
            thread_id=_int_or_none(message.get("message_thread_id")),
            surface="telegram_text",
            update_id=update_id,
            callback_id=str(callback.get("id") or ""),
            callback_data=data if isinstance(data, str) else "",
            reply_to_message=(
                message.get("reply_to_message")
                if isinstance(message.get("reply_to_message"), dict)
                else None
            ),
            raw_update=update,
        )
        return ctx

    return None


class CommandTelegramSender:
    """Fallback sender using the existing matrix-telegram-send helper."""

    def __init__(self, command: str):
        self.command = str(command or "").strip()

    def __call__(self, text: str) -> bool:
        raw = str(text or "")
        if not self.command or not raw.strip():
            return False
        try:
            argv = shlex.split(self.command) + [raw]
            proc = subprocess.run(
                argv, capture_output=True, timeout=15
            )
        except Exception as exc:
            log(
                "Telegram fallback send failed",
                type(exc).__name__,
                str(exc)[:200],
            )
            return False
        if proc.returncode != 0:
            detail = (proc.stderr or b"").decode(
                "utf-8", errors="replace"
            ).strip()
            log(
                "Telegram fallback send failed",
                proc.returncode,
                detail[:200],
            )
            return False
        return True


class TelegramChannel:
    """Sends notifications to Telegram via Bot API or Hermes fallback."""

    def __init__(
        self,
        settings,
        client=None,
        fallback_sender=None,
        token_reader=read_telegram_token,
        chat_reader=read_telegram_chat_id,
    ):
        self.settings = settings
        self.token = str(
            token_reader(
                getattr(settings, "telegram_bot_token_path", ""),
                getattr(settings, "telegram_bot_token", ""),
            )
            or ""
        ).strip()
        self.chat_id = str(
            chat_reader(
                getattr(settings, "telegram_chat_id_path", ""),
                getattr(settings, "telegram_chat_id", ""),
            )
            or ""
        ).strip()
        if client is not None:
            self.client = client
        elif self.token:
            self.client = TelegramClient(self.token)
        else:
            self.client = None
        if fallback_sender is not None:
            self.fallback_sender = fallback_sender
        else:
            command = str(
                getattr(settings, "telegram_send_command", "") or ""
            ).strip()
            self.fallback_sender = (
                CommandTelegramSender(command) if command else None
            )

    @property
    def _client_available(self) -> bool:
        if self.client is None:
            return False
        available = getattr(self.client, "available", None)
        return True if available is None else bool(available)

    @property
    def available(self) -> bool:
        return self._client_available or self.fallback_sender is not None

    @property
    def default_chat_id(self) -> str:
        return self.chat_id

    @property
    def bot_configured(self) -> bool:
        return bool(self.token)

    @staticmethod
    def _markup(buttons):
        if not buttons:
            return None
        if isinstance(buttons, dict):
            return buttons
        return inline_keyboard(buttons)

    def send(
        self,
        user_id: str,
        text: str,
        *,
        buttons=None,
        disable_notification: bool = False,
        parse_mode=None,
    ) -> bool:
        raw_text = str(text or "")
        if not raw_text.strip():
            return False
        raw_user = str(user_id or "")
        chat_id = ""
        if raw_user.startswith("tg:"):
            chat_id = raw_user[3:].strip() or self.chat_id
        else:
            chat_id = self.chat_id
        if self._client_available and chat_id:
            try:
                self.client.send_text(
                    chat_id,
                    raw_text,
                    reply_markup=self._markup(buttons),
                    parse_mode=parse_mode,
                    disable_notification=disable_notification,
                )
                return True
            except Exception as exc:
                # Never fall back after a Bot API attempt: a partial delivery
                # could be duplicated through Hermes.
                log(
                    "Telegram send failed",
                    type(exc).__name__,
                    str(exc)[:200],
                )
                return False
        if self.fallback_sender is not None:
            try:
                return bool(self.fallback_sender(raw_text))
            except Exception as exc:
                log(
                    "Telegram fallback send failed",
                    type(exc).__name__,
                    str(exc)[:200],
                )
                return False
        return False

    def send_default(
        self,
        text: str,
        *,
        buttons=None,
        disable_notification: bool = False,
        parse_mode=None,
    ) -> bool:
        user_id = self.chat_id or "default"
        return self.send(
            user_id,
            text,
            buttons=buttons,
            disable_notification=disable_notification,
            parse_mode=parse_mode,
        )

    def notify(
        self,
        user_id: str,
        text: str,
        *,
        buttons=None,
        disable_notification: bool = False,
        parse_mode=None,
    ) -> bool:
        return self.send(
            user_id,
            text,
            buttons=buttons,
            disable_notification=disable_notification,
            parse_mode=parse_mode,
        )


class TelegramBridge:
    """Long-polling bridge between Telegram updates and an on_message callback."""

    _CALLBACK_TEXTS = {"confirm": "подтверждаю", "decline": "нет"}
    _OFFSET_STATE_KEY = "telegram_update_offset"

    def __init__(
        self,
        settings,
        channel,
        on_message=None,
        client=None,
        state_store=None,
        outbox=None,
        on_update=None,
        responder=None,
        dedupe_store=None,
    ):
        self.settings = settings
        self.channel = channel
        self.on_message = on_message
        self.on_update = on_update
        self.responder = responder
        self.dedupe_store = dedupe_store
        self.client = client if client is not None else getattr(
            channel, "client", None
        )
        raw_allowed = str(
            getattr(settings, "telegram_allowed_chat_ids", "") or ""
        )
        self.allowed_chat_ids = {
            part.strip() for part in raw_allowed.split(",") if part.strip()
        }
        self.state_store = state_store if state_store is not None else outbox
        self.outbox = outbox
        self._offset_persistence_enabled = bool(
            getattr(settings, "telegram_offset_persist", True)
        )
        self.offset = None
        self._running = threading.Event()
        self._thread = None
        self._load_persisted_offset()

    # --- persisted polling offset ----------------------------------------

    def _read_persisted_offset(self):
        store = self.state_store
        if store is None or not self._offset_persistence_enabled:
            return None
        try:
            reader = getattr(store, "get_telegram_offset", None)
            if not callable(reader):
                reader = getattr(store, "load_telegram_offset", None)
            if not callable(reader):
                reader = getattr(store, "load_offset", None)
            if callable(reader):
                value = reader()
            else:
                getter = getattr(store, "get_state", None)
                if not callable(getter):
                    return None
                value = getter(self._OFFSET_STATE_KEY)
        except Exception as exc:
            log(
                "telegram offset load failed",
                type(exc).__name__,
                str(exc)[:200],
            )
            return None
        if value is None or isinstance(value, bool):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _load_persisted_offset(self):
        value = self._read_persisted_offset()
        if value is None:
            return
        if self.offset is None or value > self.offset:
            self.offset = value

    def _persist_offset(self):
        store = self.state_store
        offset = self.offset
        if (
            store is None
            or offset is None
            or not self._offset_persistence_enabled
        ):
            return
        try:
            writer = getattr(store, "set_telegram_offset", None)
            if not callable(writer):
                writer = getattr(store, "save_telegram_offset", None)
            if not callable(writer):
                writer = getattr(store, "save_offset", None)
            if callable(writer):
                writer(int(offset))
                return
            setter = getattr(store, "set_state", None)
            if callable(setter):
                setter(self._OFFSET_STATE_KEY, int(offset))
        except Exception as exc:
            log(
                "telegram offset save failed",
                type(exc).__name__,
                str(exc)[:200],
            )

    @property
    def enabled(self) -> bool:
        if not getattr(self.settings, "telegram_bridge_enabled", False):
            return False
        if self.client is None:
            return False
        available = getattr(self.client, "available", None)
        return True if available is None else bool(available)

    # --- helpers ----------------------------------------------------------

    def _allowed(self, chat_id) -> bool:
        if not self.allowed_chat_ids:
            return True
        return str(chat_id) in self.allowed_chat_ids

    @staticmethod
    def _callback_text(data) -> str:
        raw = str(data or "").strip()
        if not raw:
            return ""
        return TelegramBridge._CALLBACK_TEXTS.get(raw, raw)

    def _normalize_reply(self, result) -> dict:
        if result is None:
            return {
                "text": "",
                "buttons": None,
                "disable_notification": False,
                "parse_mode": None,
            }
        if isinstance(result, str):
            return {
                "text": result,
                "buttons": None,
                "disable_notification": False,
                "parse_mode": None,
            }
        if isinstance(result, dict):
            buttons = result.get("buttons")
            if buttons and not isinstance(buttons, dict):
                buttons = inline_keyboard(buttons)
            return {
                "text": str(result.get("text") or ""),
                "buttons": buttons or None,
                "disable_notification": bool(
                    result.get("disable_notification", False)
                ),
                "parse_mode": result.get("parse_mode"),
            }
        return {
            "text": str(result),
            "buttons": None,
            "disable_notification": False,
            "parse_mode": None,
        }

    def _send_reply(self, user_id: str, chat_id, reply: dict) -> bool:
        text = reply.get("text") or ""
        if not text.strip():
            return False
        buttons = reply.get("buttons")
        disable_notification = bool(reply.get("disable_notification", False))
        parse_mode = reply.get("parse_mode")
        if self.channel is not None:
            return self.channel.send(
                user_id,
                text,
                buttons=buttons,
                disable_notification=disable_notification,
                parse_mode=parse_mode,
            )
        if self.client is None:
            return False
        markup = buttons if isinstance(buttons, dict) else None
        if buttons and markup is None:
            markup = inline_keyboard(buttons)
        try:
            self.client.send_text(
                str(chat_id),
                text,
                reply_markup=markup,
                disable_notification=disable_notification,
                parse_mode=parse_mode,
            )
            return True
        except Exception as exc:
            log(
                "Telegram reply failed",
                type(exc).__name__,
                str(exc)[:200],
            )
            return False

    def _invoke(self, user_id: str, text: str) -> dict:
        try:
            result = self.on_message(user_id, text)
        except Exception as exc:
            log(
                "Telegram on_message failed",
                type(exc).__name__,
                str(exc)[:200],
            )
            return {}
        return self._normalize_reply(result)

    def _handle_message(self, message: dict) -> bool:
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        text = message.get("text")
        if chat_id is None or not isinstance(text, str) or not text.strip():
            return False
        if not self._allowed(chat_id):
            log("Telegram message ignored: chat not allowed", chat_id)
            return False
        user_id = f"tg:{chat_id}"
        reply = self._invoke(user_id, text)
        self._send_reply(user_id, chat_id, reply)
        return True

    def _handle_callback(self, callback_query: dict) -> bool:
        callback_id = callback_query.get("id")
        if callback_id is not None and self.client is not None:
            try:
                self.client.answer_callback_query(callback_id)
            except Exception as exc:
                log(
                    "Telegram answer_callback_query failed",
                    type(exc).__name__,
                    str(exc)[:200],
                )
        message = callback_query.get("message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None:
            sender = callback_query.get("from") or {}
            chat_id = sender.get("id")
        if chat_id is None or not self._allowed(chat_id):
            if chat_id is not None:
                log("Telegram callback ignored: chat not allowed", chat_id)
            return False
        text = self._callback_text(callback_query.get("data"))
        if not text:
            return False
        user_id = f"tg:{chat_id}"
        reply = self._invoke(user_id, text)
        self._send_reply(user_id, chat_id, reply)
        return True

    # --- structured updates -------------------------------------------------

    def _seen_already(self, update_id) -> bool:
        store = self.dedupe_store
        if store is None or update_id is None:
            return False
        marker = getattr(store, "mark_update_seen", None)
        if not callable(marker):
            return False
        try:
            return marker(update_id) is False
        except Exception as exc:
            log(
                "telegram update dedupe failed",
                type(exc).__name__,
                str(exc)[:200],
            )
            return False

    @staticmethod
    def _failure_reply(ctx: TelegramContext) -> TelegramReply:
        kind = str(ctx.kind or "message")
        if kind == "callback":
            return TelegramReply(
                suppress_reply=True,
                toast="Не удалось выполнить действие",
                show_alert=True,
            )
        return TelegramReply(
            text="⚠️ Не удалось обработать запрос. Попробуйте ещё раз."
        )

    def _deliver_structured(self, ctx: TelegramContext, reply) -> bool:
        responder = self.responder
        if responder is None:
            from .responder import TelegramReplyResponder

            responder = TelegramReplyResponder(
                self.settings,
                client=self.client,
                channel=self.channel,
            )
        try:
            return bool(responder.deliver(ctx, reply))
        except Exception as exc:
            log(
                "Telegram structured delivery failed",
                type(exc).__name__,
                str(exc)[:200],
            )
            return False

    def _handle_structured(self, update: dict, update_id=None) -> bool:
        if isinstance(update_id, int) and self._seen_already(update_id):
            return False
        ctx = parse_update(update)
        if ctx is None:
            return False
        if ctx.update_id is None and isinstance(update_id, int):
            ctx.update_id = update_id
        try:
            reply = self.on_update(ctx)
        except Exception as exc:
            log(
                "Telegram on_update failed",
                type(exc).__name__,
                str(exc)[:200],
            )
            reply = self._failure_reply(ctx)
        self._deliver_structured(ctx, reply)
        return True

    # --- polling ----------------------------------------------------------

    def poll_once(self, timeout=None) -> int:
        client = self.client
        if client is None:
            return 0
        poll_timeout = (
            getattr(self.settings, "telegram_poll_timeout", 25)
            if timeout is None
            else timeout
        )
        if self.on_update is not None:
            updates = (
                client.get_updates(
                    self.offset,
                    timeout=poll_timeout,
                    allowed_updates=list(STRUCTURED_ALLOWED_UPDATES),
                )
                or []
            )
        else:
            updates = client.get_updates(self.offset, timeout=poll_timeout) or []
        processed = 0
        for update in updates:
            if not isinstance(update, dict):
                continue
            update_id = update.get("update_id")
            advanced = False
            if isinstance(update_id, int):
                next_offset = update_id + 1
                if self.offset is None or next_offset > self.offset:
                    self.offset = next_offset
                    advanced = True
            handled = False
            try:
                if self.on_update is not None:
                    handled = self._handle_structured(update, update_id)
                elif isinstance(update.get("message"), dict):
                    handled = self._handle_message(update["message"])
                elif isinstance(update.get("callback_query"), dict):
                    handled = self._handle_callback(
                        update["callback_query"]
                    )
            except Exception as exc:
                log(
                    "Telegram update handling failed",
                    type(exc).__name__,
                    str(exc)[:200],
                )
                handled = False
            if handled:
                processed += 1
            if advanced:
                self._persist_offset()
        return processed

    def run_forever(self):
        if not self.enabled:
            return
        while not self._running.is_set():
            try:
                self.poll_once()
            except Exception as exc:
                log(
                    "Telegram poll failed",
                    type(exc).__name__,
                    str(exc)[:200],
                )
                if self._running.wait(2.0):
                    break

    def start(self) -> bool:
        self._load_persisted_offset()
        if not self.enabled:
            return False
        if self._thread is not None and self._thread.is_alive():
            return False
        self._running.clear()
        self._thread = threading.Thread(
            target=self.run_forever,
            name="telegram-bridge",
            daemon=True,
        )
        self._thread.start()
        return True

    def stop(self):
        self._running.set()
