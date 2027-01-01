"""Delivery of structured TelegramReply objects to the Bot API."""

from __future__ import annotations

from dataclasses import replace

from ...core.telegram.callbacks import inline_keyboard
from ...core.telegram.formatting import (
    MAX_MESSAGE_LEN,
    MAX_RICH_MESSAGE_LEN,
    downgrade_rich_html,
    has_markdown,
    markdown_to_rich_html,
    markdown_to_plain,
    markdown_to_telegram_html,
    split_html,
    split_message,
    strip_html,
    validate_rich_html,
)
from ...core.telegram.models import TelegramAttachment, TelegramContext, TelegramReply
from ...observability import log


def _clip_text(value, limit: int = 190) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _rich_fallback_allowed(exc) -> bool:
    """Whether a rich send was definitely rejected before delivery.

    Only known API/validation rejections may be retried through sendMessage.
    Ambiguous transport failures, rate limits, auth errors and generic client
    errors must not trigger a second send because the first one may have been
    delivered.
    """
    if isinstance(exc, (TypeError, ValueError)):
        return True
    flag = getattr(exc, "is_rich_unsupported", None)
    if callable(flag):
        try:
            return bool(flag())
        except Exception:
            return False
    if isinstance(flag, bool):
        return flag
    code = 0
    for attr in ("error_code", "status"):
        try:
            value = int(getattr(exc, attr, 0) or 0)
        except (TypeError, ValueError):
            value = 0
        if value:
            code = value
            break
    description = str(
        getattr(exc, "description", "") or getattr(exc, "message", "") or exc
    ).lower()
    blocked = (
        "chat not found",
        "bot was blocked",
        "bot was kicked",
        "user is deactivated",
        "unauthorized",
        "forbidden",
    )
    if any(marker in description for marker in blocked):
        return False
    if code in (404, 405, 501):
        return True
    if code in (400, 413, 415, 422):
        return any(
            marker in description
            for marker in (
                "rich",
                "parse",
                "entit",
                "html",
                "markdown",
                "format",
                "too long",
                "too many",
                "empty",
                "unsupported",
                "method not found",
                "not supported",
                "limit",
            )
        )
    return False


def _markup(buttons, reply_markup):
    if reply_markup is not None:
        return reply_markup
    if not buttons:
        return None
    if isinstance(buttons, dict):
        return buttons
    return inline_keyboard(buttons)


class TelegramReplyResponder:
    """Sends replies: button answers, edits, files, voice, text."""

    def __init__(
        self,
        settings,
        client=None,
        store=None,
        channel=None,
    ):
        self.settings = settings
        self.client = client
        self.store = store
        self.channel = channel

    # -- low-level helpers ----------------------------------------------

    def _client(self):
        return self.client

    def _chat_id(self, ctx: TelegramContext) -> str:
        chat = str(getattr(ctx, "chat_id", "") or "").strip()
        if chat:
            return chat
        return str(getattr(ctx, "user_id", "") or "").strip()

    @staticmethod
    def _is_blocked_error(exc) -> bool:
        for name in ("is_bot_blocked", "is_chat_not_found", "is_forbidden"):
            value = getattr(exc, name, None)
            if callable(value):
                try:
                    value = value()
                except Exception:
                    value = False
            if value:
                return True
        return False

    def _note_send_error(self, chat_id, exc):
        log(
            "telegram reply failed",
            type(exc).__name__,
            str(exc)[:200],
        )
        if self._is_blocked_error(exc) and self.store is not None:
            try:
                self.store.set_notifications_enabled(chat_id, False)
            except Exception:
                pass

    def _answer_callback(self, ctx: TelegramContext, reply: TelegramReply):
        callback_id = str(getattr(ctx, "callback_id", "") or "")
        client = self._client()
        if not callback_id or not reply.callback_answer or client is None:
            return
        answer = getattr(client, "answer_callback_query", None)
        if not callable(answer):
            return
        toast = _clip_text(reply.toast)
        try:
            try:
                answer(
                    callback_id,
                    toast or None,
                    show_alert=bool(reply.show_alert),
                )
            except TypeError:
                answer(callback_id, toast or None)
        except Exception as exc:
            log(
                "callback answer failed",
                type(exc).__name__,
                str(exc)[:200],
            )

    def _delete(self, chat_id, reply: TelegramReply) -> bool:
        message_id = reply.delete_message_id
        if message_id is None:
            return False
        client = self._client()
        deleter = getattr(client, "delete_message", None)
        if not callable(deleter):
            return False
        try:
            deleter(chat_id, message_id)
            return True
        except Exception as exc:
            log("telegram delete failed", type(exc).__name__, str(exc)[:200])
            return False

    @staticmethod
    def _attachment(item):
        if isinstance(item, TelegramAttachment):
            return {
                "filename": item.filename,
                "content": item.content,
                "mime_type": item.mime_type,
                "caption": item.caption,
                "duration": item.duration,
            }
        if isinstance(item, dict):
            return item
        return None

    def _send_documents(
        self, chat_id, reply: TelegramReply, markup, *, thread_id=None
    ) -> bool:
        client = self._client()
        sender = getattr(client, "send_document", None)
        if not callable(sender):
            return False
        sent_any = False
        for index, raw in enumerate(reply.files or ()):
            item = self._attachment(raw)
            if not item:
                continue
            filename = str(item.get("filename") or "file.bin")
            content = item.get("content") or b""
            kwargs = {
                "caption": item.get("caption") or None,
                "parse_mode": "HTML" if item.get("caption") else None,
                "reply_markup": markup if index == 0 else None,
                "disable_notification": bool(reply.disable_notification),
                "mime_type": item.get("mime_type") or None,
            }
            if reply.protect_content:
                kwargs["protect_content"] = True
            if thread_id is not None:
                kwargs["message_thread_id"] = thread_id
            try:
                sender(
                    chat_id,
                    filename,
                    bytes(content),
                    **kwargs,
                )
                sent_any = True
            except Exception as exc:
                self._note_send_error(chat_id, exc)
        return sent_any

    def _send_voice(
        self, chat_id, reply: TelegramReply, markup, *, thread_id=None
    ) -> bool:
        item = self._attachment(reply.voice)
        if not item:
            return False
        client = self._client()
        sender = getattr(client, "send_voice", None)
        if not callable(sender):
            return False
        caption = _clip_text(reply.text, 1000) if reply.text else None
        kwargs = {
            "caption": caption,
            "duration": item.get("duration"),
            "reply_markup": markup,
            "disable_notification": bool(reply.disable_notification),
            "mime_type": str(item.get("mime_type") or "audio/ogg"),
        }
        if reply.protect_content:
            kwargs["protect_content"] = True
        if thread_id is not None:
            kwargs["message_thread_id"] = thread_id
        try:
            sender(
                chat_id,
                str(item.get("filename") or "reply.ogg"),
                bytes(item.get("content") or b""),
                **kwargs,
            )
            return True
        except Exception as exc:
            self._note_send_error(chat_id, exc)
            return False

    def _send_chunk(
        self,
        chat_id,
        chunk,
        *,
        markup,
        parse_mode,
        reply: TelegramReply,
        reply_to=None,
        thread_id=None,
    ) -> bool:
        client = self._client()
        if client is None:
            return False
        sender = getattr(client, "send_message", None)
        if callable(sender):
            kwargs = {
                "reply_markup": markup,
                "parse_mode": parse_mode,
                "disable_notification": bool(reply.disable_notification),
                "protect_content": bool(reply.protect_content),
                "reply_to_message_id": reply_to,
            }
            if thread_id is not None:
                kwargs["message_thread_id"] = thread_id
            try:
                sender(chat_id, chunk, **kwargs)
                return True
            except TypeError:
                pass
            except Exception as exc:
                self._note_send_error(chat_id, exc)
                return False
        alt = getattr(client, "send_text", None)
        if callable(alt):
            kwargs = {
                "reply_markup": markup,
                "parse_mode": parse_mode,
                "disable_notification": bool(reply.disable_notification),
            }
            if thread_id is not None:
                kwargs["message_thread_id"] = thread_id
            try:
                alt(chat_id, chunk, **kwargs)
                return True
            except TypeError:
                # Older client wrappers may not accept message_thread_id.
                try:
                    alt(
                        chat_id,
                        chunk,
                        reply_markup=markup,
                        parse_mode=parse_mode,
                        disable_notification=bool(reply.disable_notification),
                    )
                    return True
                except Exception as exc:
                    self._note_send_error(chat_id, exc)
                    return False
            except Exception as exc:
                self._note_send_error(chat_id, exc)
                return False
        return False

    def _send_rendered_text(
        self,
        chat_id,
        text,
        parse_mode,
        reply: TelegramReply,
        markup,
        reply_to,
        thread_id=None,
    ) -> bool:
        raw = str(text or "")
        if not raw.strip():
            return False
        if parse_mode and str(parse_mode).upper() == "HTML":
            chunks = split_html(raw, MAX_MESSAGE_LEN)
        else:
            chunks = split_message(raw, MAX_MESSAGE_LEN)
        if not chunks:
            return False
        ok = False
        for index, chunk in enumerate(chunks):
            sent = self._send_chunk(
                chat_id,
                chunk,
                markup=markup if index == len(chunks) - 1 else None,
                parse_mode=parse_mode,
                reply=reply,
                reply_to=reply_to if index == 0 else None,
                thread_id=thread_id,
            )
            ok = ok or sent
        return ok

    @staticmethod
    def _thread_id(ctx) -> int | None:
        if ctx is None:
            return None
        value = getattr(ctx, "thread_id", None)
        return value

    @staticmethod
    def _reply_to(reply: TelegramReply, ctx) -> int | None:
        explicit = reply.reply_to_message_id
        if explicit is not None:
            return explicit
        source = ctx if ctx is not None else getattr(reply, "_ctx", None)
        return getattr(source, "message_id", None) if source is not None else None

    def _send_text(
        self, chat_id, reply: TelegramReply, markup, ctx=None
    ) -> bool:
        text = str(reply.text or "")
        if not text.strip():
            return False
        reply_to = self._reply_to(reply, ctx)
        thread_id = self._thread_id(
            ctx if ctx is not None else getattr(reply, "_ctx", None)
        )
        return self._send_rendered_text(
            chat_id,
            text,
            reply.parse_mode,
            reply,
            markup,
            reply_to,
            thread_id,
        )

    def _send_markdown_standard(
        self,
        chat_id,
        text,
        reply: TelegramReply,
        markup,
        reply_to,
        thread_id=None,
    ) -> bool:
        try:
            rendered = markdown_to_telegram_html(text)
        except Exception as exc:
            log(
                "markdown html fallback failed",
                type(exc).__name__,
                str(exc)[:160],
            )
            rendered = ""
        if rendered.strip():
            return self._send_rendered_text(
                chat_id,
                rendered,
                "HTML",
                reply,
                markup,
                reply_to,
                thread_id,
            )
        return self._send_rendered_text(
            chat_id, text, None, reply, markup, reply_to, thread_id
        )

    @staticmethod
    def _validated_rich_chunks(html):
        raw = str(html or "")
        if not raw.strip():
            return None
        try:
            if len(raw) <= MAX_RICH_MESSAGE_LEN:
                validate_rich_html(raw)
                return [raw]
            chunks = split_html(raw, MAX_RICH_MESSAGE_LEN)
            out = []
            for chunk in chunks:
                if not chunk.strip() or len(chunk) > MAX_RICH_MESSAGE_LEN:
                    return None
                validate_rich_html(chunk)
                out.append(chunk)
            return out or None
        except Exception:
            return None

    @staticmethod
    def _downgrade_rich_chunks(chunks) -> str:
        parts = []
        for chunk in chunks or ():
            try:
                degraded = downgrade_rich_html(chunk)
            except Exception:
                degraded = ""
            if degraded.strip():
                parts.append(degraded.strip())
                continue
            try:
                plain = strip_html(chunk).strip()
            except Exception:
                plain = ""
            if plain:
                parts.append(plain)
        return "\n\n".join(parts)

    def _rich_sender(self):
        client = self._client()
        if client is None:
            return None
        sender = getattr(client, "send_rich_message", None)
        return sender if callable(sender) else None

    def _send_rich_chunk(
        self,
        chat_id,
        html,
        *,
        reply: TelegramReply,
        markup,
        reply_to=None,
        thread_id=None,
    ) -> None:
        sender = self._rich_sender()
        if sender is None:
            raise TypeError("send_rich_message is not available")
        kwargs = {
            "html": html,
            "reply_markup": markup,
            "disable_notification": bool(reply.disable_notification),
        }
        if reply.protect_content:
            kwargs["protect_content"] = True
        if reply_to is not None:
            kwargs["reply_to_message_id"] = reply_to
        if thread_id is not None:
            kwargs["message_thread_id"] = thread_id
        sender(chat_id, **kwargs)

    def _send_rich_chunks(
        self,
        chat_id,
        chunks,
        *,
        reply: TelegramReply,
        markup,
        reply_to=None,
        thread_id=None,
    ):
        if self._rich_sender() is None:
            return "fallback", 0
        sent = 0
        for index, html in enumerate(chunks):
            try:
                self._send_rich_chunk(
                    chat_id,
                    html,
                    reply=reply,
                    markup=markup if index == len(chunks) - 1 else None,
                    reply_to=reply_to if index == 0 else None,
                    thread_id=thread_id,
                )
                sent += 1
            except Exception as exc:
                if _rich_fallback_allowed(exc):
                    log(
                        "rich message rejected, using fallback",
                        type(exc).__name__,
                        str(exc)[:160],
                    )
                    return "fallback", sent
                self._note_send_error(chat_id, exc)
                log(
                    "rich message failed without resend",
                    type(exc).__name__,
                    str(exc)[:160],
                )
                return "ambiguous", sent
        return "sent", sent

    def _deliver_markdown_rich(
        self,
        chat_id,
        text,
        reply: TelegramReply,
        markup,
        reply_to,
        thread_id=None,
    ):
        if self._rich_sender() is None:
            return False, False
        try:
            rich_html = markdown_to_rich_html(text)
        except Exception as exc:
            log(
                "markdown rich conversion failed",
                type(exc).__name__,
                str(exc)[:160],
            )
            return False, False
        chunks = self._validated_rich_chunks(rich_html)
        if not chunks:
            return False, False
        state, sent = self._send_rich_chunks(
            chat_id,
            chunks,
            reply=reply,
            markup=markup,
            reply_to=reply_to,
            thread_id=thread_id,
        )
        if state == "sent":
            return True, sent > 0
        if state == "fallback":
            if sent == 0:
                ok = self._send_markdown_standard(
                    chat_id, text, reply, markup, reply_to, thread_id
                )
                return True, ok
            remainder = self._downgrade_rich_chunks(chunks[sent:])
            if remainder.strip():
                self._send_rendered_text(
                    chat_id,
                    remainder,
                    "HTML",
                    reply,
                    markup,
                    None,
                    thread_id,
                )
            return True, True
        # Ambiguous transport failure: never resend the failed rich chunk.
        return True, sent > 0

    def _edit_text(
        self,
        chat_id,
        message_id,
        reply: TelegramReply,
        markup,
        *,
        thread_id=None,
    ) -> bool:
        client = self._client()
        editor = getattr(client, "edit_message_text", None)
        if not callable(editor):
            return False
        text = str(reply.text or "")
        if not text.strip():
            if markup is not None and callable(
                getattr(client, "edit_message_reply_markup", None)
            ):
                try:
                    client.edit_message_reply_markup(
                        chat_id, message_id, reply_markup=markup
                    )
                    return True
                except Exception as exc:
                    if "not modified" in str(exc).lower():
                        return True
                    log("edit markup failed", type(exc).__name__, str(exc)[:200])
            return False
        parse_mode = reply.parse_mode
        if not parse_mode and has_markdown(text):
            try:
                text = markdown_to_telegram_html(text)
                parse_mode = "HTML"
            except Exception as exc:
                log(
                    "edit markdown fallback failed",
                    type(exc).__name__,
                    str(exc)[:160],
                )
        if parse_mode and str(parse_mode).upper() == "HTML":
            chunks = split_html(text, MAX_MESSAGE_LEN)
        else:
            chunks = split_message(text, MAX_MESSAGE_LEN)
        if not chunks:
            return False
        try:
            editor(
                chat_id,
                message_id,
                chunks[0],
                reply_markup=markup,
                parse_mode=parse_mode,
            )
        except Exception as exc:
            if "not modified" in str(exc).lower():
                pass
            else:
                log("edit reply failed", type(exc).__name__, str(exc)[:200])
                return False
        for chunk in chunks[1:]:
            self._send_chunk(
                chat_id,
                chunk,
                markup=None,
                parse_mode=parse_mode,
                reply=reply,
                thread_id=thread_id,
            )
        return True

    def _try_rich(self, chat_id, reply: TelegramReply, markup, ctx=None) -> bool:
        rich = str(reply.rich_html or "")
        chunks = self._validated_rich_chunks(rich)
        if not chunks or self._rich_sender() is None:
            return False
        state, sent = self._send_rich_chunks(
            chat_id,
            chunks,
            reply=reply,
            markup=markup,
            reply_to=self._reply_to(reply, ctx),
            thread_id=self._thread_id(ctx),
        )
        return state == "sent" and sent > 0

    def deliver(self, ctx: TelegramContext, reply: TelegramReply | None) -> bool:
        if not isinstance(ctx, TelegramContext):
            return False
        if reply is None:
            reply = TelegramReply(handled=True, text="", callback_answer=True)
        if not isinstance(reply, TelegramReply):
            # Tolerate dict/string results from simple test handlers.
            if isinstance(reply, str):
                reply = TelegramReply(text=reply)
            elif isinstance(reply, dict):
                reply = TelegramReply(**reply)
            else:
                return False

        kind = str(ctx.kind or "message")
        if kind == "callback":
            self._answer_callback(ctx, reply)
            if reply.suppress_reply:
                return True
            if reply.delete_message_id is not None and not (
                reply.text or reply.files or reply.voice
            ):
                return self._delete(self._chat_id(ctx), reply)

        chat_id = self._chat_id(ctx)
        if not chat_id:
            return False
        markup = _markup(reply.buttons, reply.reply_markup)
        thread_id = self._thread_id(ctx)
        reply_to = self._reply_to(reply, ctx)
        rich_unavailable = False

        if reply.delete_message_id is not None:
            self._delete(chat_id, reply)
            if not (reply.text or reply.files or reply.voice):
                return True

        if reply.rich_html:
            rich = str(reply.rich_html)
            chunks = self._validated_rich_chunks(rich)
            if chunks and self._rich_sender() is not None:
                state, sent = self._send_rich_chunks(
                    chat_id,
                    chunks,
                    reply=reply,
                    markup=markup,
                    reply_to=reply_to,
                    thread_id=thread_id,
                )
                if state == "sent":
                    if reply.files:
                        self._send_documents(
                            chat_id, reply, None, thread_id=thread_id
                        )
                    return sent > 0
                if state == "fallback":
                    rich_unavailable = True
                    if sent > 0:
                        remainder = self._downgrade_rich_chunks(chunks[sent:])
                        if remainder.strip():
                            self._send_rendered_text(
                                chat_id,
                                remainder,
                                "HTML",
                                reply,
                                markup,
                                None,
                                thread_id,
                            )
                        if reply.files:
                            self._send_documents(
                                chat_id, reply, None, thread_id=thread_id
                            )
                        return True
                    if not reply.text:
                        degraded = downgrade_rich_html(rich)
                        if degraded.strip():
                            reply = replace(
                                reply,
                                text=degraded,
                                parse_mode="HTML",
                                rich_html=None,
                            )
                        else:
                            reply = replace(reply, rich_html=None)
                elif state == "ambiguous":
                    # Do not resend the rich message through sendMessage:
                    # Telegram may already have delivered it.
                    if reply.files:
                        docs_ok = self._send_documents(
                            chat_id, reply, None, thread_id=thread_id
                        )
                        return sent > 0 or docs_ok
                    return sent > 0
            else:
                rich_unavailable = True
                if not reply.text:
                    degraded = downgrade_rich_html(rich)
                    if degraded.strip():
                        reply = replace(
                            reply,
                            text=degraded,
                            parse_mode="HTML",
                            rich_html=None,
                        )
                    else:
                        reply = replace(reply, rich_html=None)

        edit_id = reply.edit_message_id
        if edit_id is None and kind == "callback" and ctx.message_id is not None:
            edit_id = ctx.message_id
        edited = False
        if reply.edit_text and edit_id is not None:
            edited = self._edit_text(
                chat_id, edit_id, reply, markup, thread_id=thread_id
            )

        ok = edited
        if reply.voice:
            words = str(reply.text or "")
            if reply.parse_mode:
                plain = strip_html(words)
            else:
                plain = markdown_to_plain(words) if has_markdown(words) else words
            # A caption is plain and short. Anything longer, or with code, is
            # also written out in full as its own message.
            fits = len(plain) <= 1000 and "```" not in words
            spoken = replace(reply, text=plain if fits else "")
            under = markup if fits and not ok else None
            if self._send_voice(chat_id, spoken, under, thread_id=thread_id):
                ok = True
                if not fits and not edited:
                    ok = self.deliver(
                        replace(ctx, kind="message"), replace(reply, voice=None)
                    )
                    return ok
                if reply.files:
                    self._send_documents(
                        chat_id, reply, None, thread_id=thread_id
                    )
                return True
        if reply.text and not edited:
            text = str(reply.text)
            is_markdown = not reply.parse_mode and has_markdown(text)
            if is_markdown and not rich_unavailable:
                handled, rich_ok = self._deliver_markdown_rich(
                    chat_id,
                    text,
                    reply,
                    markup,
                    reply_to,
                    thread_id,
                )
                if handled:
                    ok = rich_ok or ok
                else:
                    ok = (
                        self._send_markdown_standard(
                            chat_id,
                            text,
                            reply,
                            markup,
                            reply_to,
                            thread_id,
                        )
                        or ok
                    )
            elif is_markdown:
                ok = (
                    self._send_markdown_standard(
                        chat_id,
                        text,
                        reply,
                        markup,
                        reply_to,
                        thread_id,
                    )
                    or ok
                )
            else:
                ok = self._send_text(chat_id, reply, markup, ctx=ctx) or ok
        elif reply.text and edited and len(str(reply.text)) > MAX_MESSAGE_LEN:
            # Split leftovers were already sent by _edit_text.
            pass
        if reply.files:
            ok = (
                self._send_documents(
                    chat_id,
                    reply,
                    None if ok else markup,
                    thread_id=thread_id,
                )
                or ok
            )
        return ok


__all__ = ["TelegramReplyResponder"]
