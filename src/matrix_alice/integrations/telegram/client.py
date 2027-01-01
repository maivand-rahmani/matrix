"""Telegram Bot API client built on the shared stdlib HTTP connection pool.

The bot token is never logged or included in error messages.  Requests are
JSON POSTs (or multipart uploads for files) to
``{api_base}/bot{token}/{method}``.
"""

from __future__ import annotations

import json
import time
import zlib
import uuid

from ...core.telegram.formatting import (
    MAX_RICH_MESSAGE_LEN,
    split_message as _core_split_message,
    validate_rich_html,
    validate_rich_markdown,
)
from ..http import HttpConnectionPool

API_BASE = "https://api.telegram.org"
MAX_MESSAGE_LEN = 4096
USER_AGENT = "matrix-alice/1.0"
MAX_RETRY_AFTER_WAIT = 5.0


MAX_WIDGET_HTML_BYTES = 32768
MAX_WIDGET_COMPRESSED_BYTES = 4096
MAX_WIDGET_STATE_BYTES = 1024

class TelegramError(RuntimeError):
    """Raised when the Telegram Bot API rejects or fails a request."""

    def __init__(
        self,
        message,
        *,
        status: int = 0,
        error_code: int = 0,
        description: str = "",
        retry_after: float | None = None,
    ):
        super().__init__(message)
        self.status = int(status or 0)
        self.error_code = int(error_code or 0)
        self.description = str(description or "")
        self.retry_after = retry_after

    @property
    def is_rate_limit(self) -> bool:
        return (
            self.error_code == 429
            or self.status == 429
            or "too many requests" in self.description.lower()
        )

    @property
    def is_forbidden(self) -> bool:
        return self.error_code == 403 or self.status == 403

    @property
    def is_conflict(self) -> bool:
        return self.error_code == 409 or self.status == 409

    @property
    def is_parse_error(self) -> bool:
        low = self.description.lower()
        return "can't parse entities" in low or "can't find end" in low

    @property
    def is_message_not_modified(self) -> bool:
        return "message is not modified" in self.description.lower()

    @property
    def is_query_too_old(self) -> bool:
        return "query is too old" in self.description.lower()

    @property
    def is_bot_blocked(self) -> bool:
        low = self.description.lower()
        return "bot was blocked" in low or "user is deactivated" in low

    @property
    def is_chat_not_found(self) -> bool:
        low = self.description.lower()
        return "chat not found" in low or "bot was kicked" in low

    @property
    def is_transport_error(self) -> bool:
        if self.status == 0 and self.error_code == 0:
            return True
        return self.status >= 500 and self.status not in (501,)

    @property
    def is_rich_unsupported(self) -> bool:
        """True only when a rich send was definitely rejected before delivery.

        Ambiguous transport errors, rate limits, auth/permission errors and
        blocked chats return False so callers do not resend a duplicate via
        ``sendMessage``.
        """
        code = int(self.error_code or self.status or 0)
        low = (self.description or str(self)).lower()
        blocked_markers = (
            "chat not found",
            "bot was blocked",
            "bot was kicked",
            "user is deactivated",
            "unauthorized",
            "forbidden",
        )
        if any(marker in low for marker in blocked_markers):
            return False
        if code in (404, 405, 501):
            return True
        if code in (400, 413, 415, 422):
            markers = (
                "rich",
                "parse",
                "entit",
                "html",
                "markdown",
                "format",
                "too long",
                "too many",
                "too big",
                "empty",
                "unsupported",
                "unknown method",
                "not supported",
                "can't find end",
                "limit",
                "button",
                "reply markup",
            )
            return any(marker in low for marker in markers)
        if any(
            marker in low
            for marker in (
                "method not found",
                "unknown method",
                "rich messages are not supported",
                "rich message is not supported",
                "not implemented",
            )
        ):
            return True
        return False


def _read_value(path, env_value="") -> str:
    value = str(env_value or "").strip()
    if value:
        return value
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def read_telegram_token(path, env_value="") -> str:
    """Return the bot token from the env override or the secret file."""
    return _read_value(path, env_value)


def read_telegram_chat_id(path, env_value="") -> str:
    """Return the default chat id from the env override or the secret file."""
    return _read_value(path, env_value)


def inline_keyboard(rows) -> dict:
    """Build a Telegram inline_keyboard markup from rows of (label, data)."""
    keyboard = []
    for row in rows or ():
        buttons = []
        for item in row or ():
            if isinstance(item, dict):
                if item.get("text") or item.get("callback_data"):
                    buttons.append(dict(item))
                continue
            try:
                label, data = item
            except (TypeError, ValueError):
                continue
            if label is None and data is None:
                continue
            label = str(label if label is not None else "")
            data = str(data if data is not None else "")
            if not label and not data:
                continue
            buttons.append({"text": label, "callback_data": data})
        if buttons:
            keyboard.append(buttons)
    return {"inline_keyboard": keyboard}


def split_message(text, limit=MAX_MESSAGE_LEN) -> list[str]:
    """Split text into chunks no longer than limit, preferring line/word breaks."""
    return _core_split_message(text, limit=limit)


def _encode_multipart(fields: dict, files: dict):
    boundary = "----MatrixAlice" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for name, value in (fields or {}).items():
        if value is None:
            continue
        if isinstance(value, (dict, list)):
            text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        elif isinstance(value, bool):
            text = "true" if value else "false"
        else:
            text = str(value)
        chunks.append(
            f"--{boundary}\r\n".encode("utf-8")
        )
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(
                "utf-8"
            )
        )
        chunks.append(text.encode("utf-8"))
        chunks.append(b"\r\n")
    for field, item in (files or {}).items():
        if isinstance(item, (list, tuple)):
            filename, content, mime = (list(item) + ["", "", ""])[:3]
        else:
            continue
        if isinstance(content, str):
            content = content.encode("utf-8")
        mime = str(mime or "application/octet-stream")
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        safe_name = str(filename or "file.bin").replace('"', "_")
        chunks.append(
            (
                f'Content-Disposition: form-data; name="{field}"; '
                f'filename="{safe_name}"\r\n'
                f"Content-Type: {mime}\r\n\r\n"
            ).encode("utf-8")
        )
        chunks.append(bytes(content or b""))
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(chunks)
    content_type = f"multipart/form-data; boundary={boundary}"
    return body, content_type


class TelegramClient:
    """Minimal Telegram Bot API client (send, edits, polling)."""

    def __init__(
        self,
        token,
        timeout: float = 10.0,
        pool=None,
        api_base: str = API_BASE,
        *,
        sleep=None,
        max_retry_after_wait: float = MAX_RETRY_AFTER_WAIT,
    ):
        self._token = str(token or "").strip()
        self.timeout = float(timeout)
        self.api_base = str(api_base or API_BASE).rstrip("/")
        self.pool = pool if pool is not None else HttpConnectionPool(
            default_timeout=self.timeout
        )
        self._sleep = sleep or time.sleep
        self.max_retry_after_wait = float(max_retry_after_wait)

    @property
    def available(self) -> bool:
        return bool(self._token)

    def __repr__(self) -> str:
        return (
            f"TelegramClient(api_base={self.api_base!r}, "
            f"available={self.available})"
        )

    # --- internals --------------------------------------------------------

    def _sanitize(self, value) -> str:
        text = str(value)
        if self._token:
            text = text.replace(self._token, "***")
        return text

    def _call(
        self,
        method: str,
        payload: dict | None = None,
        *,
        request_timeout: float | None = None,
        files: dict | None = None,
        retry_429: bool = True,
    ):
        if not self._token:
            raise TelegramError("Telegram bot token is not configured")
        url = f"{self.api_base}/bot{self._token}/{method}"
        if files:
            body, content_type = _encode_multipart(payload or {}, files)
        else:
            body = json.dumps(
                payload or {}, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
            content_type = "application/json"
        headers = {
            "Content-Type": content_type,
            "User-Agent": USER_AGENT,
        }
        timeout = self.timeout if request_timeout is None else request_timeout
        try:
            resp = self.pool.request(
                "POST", url, headers=headers, body=body, timeout=timeout
            )
        except Exception as exc:
            raise TelegramError(
                f"Telegram {method} request failed: {self._sanitize(exc)}"
            ) from exc

        try:
            data = resp.json()
        except Exception:
            data = None
        status = getattr(resp, "status", 0)
        if status >= 400 or not isinstance(data, dict) or not data.get("ok"):
            description = ""
            error_code = 0
            retry_after = None
            if isinstance(data, dict):
                description = str(data.get("description") or "")
                try:
                    error_code = int(data.get("error_code") or 0)
                except (TypeError, ValueError):
                    error_code = 0
                params = data.get("parameters")
                if isinstance(params, dict):
                    try:
                        retry_after = float(params.get("retry_after"))
                    except (TypeError, ValueError):
                        retry_after = None
            if not description:
                description = self._sanitize(
                    str(getattr(resp, "text", ""))[:300]
                )
            error = TelegramError(
                f"Telegram {method} failed ({status}): "
                f"{self._sanitize(description)}",
                status=status,
                error_code=error_code or (status if status >= 400 else 0),
                description=self._sanitize(description),
                retry_after=retry_after,
            )
            if (
                retry_429
                and error.is_rate_limit
                and retry_after is not None
                and 0 <= retry_after <= self.max_retry_after_wait
            ):
                self._sleep(retry_after)
                return self._call(
                    method,
                    payload,
                    request_timeout=request_timeout,
                    files=files,
                    retry_429=False,
                )
            raise error
        return data

    @staticmethod
    def _result_dict(payload: dict) -> dict:
        result = payload.get("result")
        return result if isinstance(result, dict) else payload

    @staticmethod
    def _result_value(payload: dict):
        return payload.get("result")

    # --- public API: messages --------------------------------------------

    def send_message(
        self,
        chat_id,
        text,
        *,
        reply_markup=None,
        parse_mode=None,
        disable_notification: bool = False,
        message_thread_id=None,
        protect_content: bool = False,
        reply_to_message_id=None,
    ) -> dict:
        def build(plain_text, mode):
            body = {"chat_id": chat_id, "text": str(plain_text)}
            if mode:
                body["parse_mode"] = mode
            if reply_markup:
                body["reply_markup"] = reply_markup
            if disable_notification:
                body["disable_notification"] = True
            if message_thread_id is not None:
                body["message_thread_id"] = int(message_thread_id)
            if protect_content:
                body["protect_content"] = True
            if reply_to_message_id is not None:
                body["reply_parameters"] = {
                    "message_id": int(reply_to_message_id)
                }
            return body

        try:
            payload = self._call("sendMessage", build(text, parse_mode))
        except TelegramError as exc:
            if not parse_mode or not exc.is_parse_error:
                raise
            plain = text
            try:
                from ...core.telegram.formatting import strip_html

                plain = strip_html(text)
            except Exception:
                plain = str(text)
            payload = self._call("sendMessage", build(plain, None))
        return self._result_dict(payload)

    def send_text(
        self,
        chat_id,
        text,
        *,
        reply_markup=None,
        parse_mode=None,
        disable_notification: bool = False,
        message_thread_id=None,
        protect_content: bool = False,
        reply_to_message_id=None,
    ) -> list[dict]:
        chunks = split_message(text)
        results = []
        for index, chunk in enumerate(chunks):
            markup = reply_markup if index == 0 else None
            reply_to = reply_to_message_id if index == 0 else None
            results.append(
                self.send_message(
                    chat_id,
                    chunk,
                    reply_markup=markup,
                    parse_mode=parse_mode,
                    disable_notification=disable_notification,
                    message_thread_id=message_thread_id,
                    protect_content=protect_content,
                    reply_to_message_id=reply_to,
                )
            )
        return results

    def edit_message_text(
        self,
        chat_id,
        message_id,
        text,
        *,
        reply_markup=None,
        parse_mode=None,
        disable_web_page_preview=None,
    ) -> dict:
        def build(plain_text, mode):
            body = {
                "chat_id": chat_id,
                "message_id": int(message_id),
                "text": str(plain_text),
            }
            if mode:
                body["parse_mode"] = mode
            if reply_markup is not None:
                body["reply_markup"] = reply_markup
            if disable_web_page_preview is not None:
                body["link_preview_options"] = {
                    "is_disabled": bool(disable_web_page_preview)
                }
            return body

        try:
            payload = self._call("editMessageText", build(text, parse_mode))
        except TelegramError as exc:
            if not parse_mode or not exc.is_parse_error:
                raise
            plain = text
            try:
                from ...core.telegram.formatting import strip_html

                plain = strip_html(text)
            except Exception:
                plain = str(text)
            payload = self._call("editMessageText", build(plain, None))
        return self._result_dict(payload)

    def edit_message_reply_markup(
        self, chat_id, message_id, *, reply_markup=None
    ) -> dict:
        body = {
            "chat_id": chat_id,
            "message_id": int(message_id),
            "reply_markup": reply_markup or {"inline_keyboard": []},
        }
        return self._result_dict(self._call("editMessageReplyMarkup", body))

    def delete_message(self, chat_id, message_id) -> bool:
        payload = self._call(
            "deleteMessage",
            {"chat_id": chat_id, "message_id": int(message_id)},
        )
        return bool(payload.get("result", True))

    def send_chat_action(
        self, chat_id, action: str = "typing", *, message_thread_id=None
    ) -> bool:
        body = {"chat_id": chat_id, "action": str(action or "typing")}
        if message_thread_id is not None:
            body["message_thread_id"] = int(message_thread_id)
        payload = self._call("sendChatAction", body)
        return bool(payload.get("result", True))

    def send_rich_message(
        self,
        chat_id,
        *,
        html=None,
        markdown=None,
        reply_markup=None,
        disable_notification: bool = False,
        message_thread_id=None,
        protect_content: bool = False,
        reply_to_message_id=None,
    ) -> dict:
        if (html is None) == (markdown is None):
            raise ValueError("exactly one of html or markdown is required")
        rich = {}
        if html is not None:
            rich["html"] = validate_rich_html(str(html))
        else:
            rich["markdown"] = validate_rich_markdown(str(markdown))
        body = {"chat_id": chat_id, "rich_message": rich}
        if reply_markup is not None:
            body["reply_markup"] = reply_markup
        if disable_notification:
            body["disable_notification"] = True
        if message_thread_id is not None:
            body["message_thread_id"] = int(message_thread_id)
        if protect_content:
            body["protect_content"] = True
        if reply_to_message_id is not None:
            body["reply_parameters"] = {
                "message_id": int(reply_to_message_id)
            }
        return self._result_dict(self._call("sendRichMessage", body))

    def send_message_draft(
        self,
        chat_id,
        draft_id,
        text,
        *,
        parse_mode=None,
        message_thread_id=None,
    ) -> bool:
        """Show a temporary preview of a message being written (private chats)."""
        body = {
            "chat_id": chat_id,
            "draft_id": int(draft_id),
            "text": str(text),
        }
        if parse_mode:
            body["parse_mode"] = parse_mode
        if message_thread_id is not None:
            body["message_thread_id"] = int(message_thread_id)
        payload = self._call("sendMessageDraft", body, retry_429=False)
        return bool(payload.get("result", True))

    # --- public API: files and voice -------------------------------------

    def get_file(self, file_id) -> dict:
        payload = self._call("getFile", {"file_id": str(file_id)})
        return self._result_dict(payload)

    def download_file(self, file_path, *, max_bytes=None) -> bytes:
        if not self._token:
            raise TelegramError("Telegram bot token is not configured")
        path = str(file_path or "").lstrip("/")
        if not path:
            raise TelegramError("Telegram file path is empty")
        url = f"{self.api_base}/file/bot{self._token}/{path}"
        try:
            resp = self.pool.request(
                "GET",
                url,
                headers={"User-Agent": USER_AGENT},
                timeout=max(self.timeout, 30.0),
            )
        except Exception as exc:
            raise TelegramError(
                f"Telegram file download failed: {self._sanitize(exc)}"
            ) from exc
        status = getattr(resp, "status", 0)
        if status >= 400:
            raise TelegramError(
                f"Telegram file download failed ({status}): "
                f"{self._sanitize(getattr(resp, 'text', '')[:200])}",
                status=status,
            )
        content = bytes(getattr(resp, "body", b"") or b"")
        if max_bytes is not None and len(content) > int(max_bytes):
            raise TelegramError(
                f"Telegram file is too large: {len(content)} bytes"
            )
        return content

    def send_document(
        self,
        chat_id,
        filename,
        content,
        *,
        caption=None,
        parse_mode=None,
        reply_markup=None,
        disable_notification: bool = False,
        protect_content: bool = False,
        mime_type=None,
        message_thread_id=None,
    ) -> dict:
        fields = {"chat_id": chat_id}
        if caption:
            fields["caption"] = str(caption)
        if parse_mode and caption:
            fields["parse_mode"] = parse_mode
        if reply_markup is not None:
            fields["reply_markup"] = reply_markup
        if disable_notification:
            fields["disable_notification"] = True
        if protect_content:
            fields["protect_content"] = True
        if message_thread_id is not None:
            fields["message_thread_id"] = int(message_thread_id)
        files = {
            "document": (
                str(filename or "file.bin"),
                content or b"",
                str(mime_type or "application/octet-stream"),
            )
        }
        payload = self._call(
            "sendDocument",
            fields,
            files=files,
            request_timeout=max(self.timeout, 60.0),
        )
        return self._result_dict(payload)

    def send_voice(
        self,
        chat_id,
        filename,
        content,
        *,
        caption=None,
        parse_mode=None,
        duration=None,
        reply_markup=None,
        disable_notification: bool = False,
        protect_content: bool = False,
        mime_type: str = "audio/ogg",
        message_thread_id=None,
    ) -> dict:
        fields = {"chat_id": chat_id}
        if caption:
            fields["caption"] = str(caption)
        if parse_mode and caption:
            fields["parse_mode"] = parse_mode
        if duration is not None:
            fields["duration"] = int(duration)
        if reply_markup is not None:
            fields["reply_markup"] = reply_markup
        if disable_notification:
            fields["disable_notification"] = True
        if protect_content:
            fields["protect_content"] = True
        if message_thread_id is not None:
            fields["message_thread_id"] = int(message_thread_id)
        files = {
            "voice": (
                str(filename or "voice.ogg"),
                content or b"",
                str(mime_type or "audio/ogg"),
            )
        }
        payload = self._call(
            "sendVoice",
            fields,
            files=files,
            request_timeout=max(self.timeout, 60.0),
        )
        return self._result_dict(payload)

    # --- public API: callback queries / commands / menu ------------------

    # --- public API: message widgets (Bot API 10.4) ----------------------

    @staticmethod
    def _widget_state(value) -> str:
        text = str(value or "")
        if len(text.encode("utf-8")) > MAX_WIDGET_STATE_BYTES:
            raise ValueError("widget state exceeds 1024 bytes")
        return text

    @staticmethod
    def _widget_html(html) -> str:
        """Telegram's limits, checked here so a bad page never leaves."""
        raw = str(html or "")
        data = raw.encode("utf-8")
        if not data or "\x00" in raw or len(data) > MAX_WIDGET_HTML_BYTES:
            raise ValueError("widget html must be 1-32768 bytes without NUL")
        if len(zlib.compress(data, 9)) > MAX_WIDGET_COMPRESSED_BYTES:
            raise ValueError("widget html exceeds 4096 bytes compressed")
        return raw

    def send_widget(
        self,
        chat_id,
        html,
        *,
        chat_data=None,
        caption=None,
        allow_queries: bool = True,
        reply_markup=None,
        message_thread_id=None,
    ) -> dict:
        body = {"chat_id": chat_id, "html": self._widget_html(html)}
        if chat_data is not None:
            body["chat_data"] = self._widget_state(chat_data)
        if caption:
            body["caption"] = str(caption)[:1024]
        if allow_queries:
            body["allow_queries"] = True
        if reply_markup is not None:
            body["reply_markup"] = reply_markup
        if message_thread_id is not None:
            body["message_thread_id"] = int(message_thread_id)
        return self._result_dict(self._call("sendWidget", body))

    def edit_message_widget_data(self, chat_id, message_id, *, chat_data) -> bool:
        body = {
            "chat_id": chat_id,
            "message_id": int(message_id),
            "chat_data": self._widget_state(chat_data),
        }
        return bool(self._call("editMessageWidgetData", body).get("result", True))

    def answer_widget_query(self, widget_query_id, data=None) -> bool:
        body = {"widget_query_id": str(widget_query_id or "")}
        if data is not None:
            body["data"] = self._widget_state(data)
        return bool(self._call("answerWidgetQuery", body).get("result", True))

    def answer_callback_query(
        self,
        callback_query_id,
        text=None,
        *,
        show_alert: bool = False,
        url=None,
        cache_time=None,
    ) -> dict:
        body = {"callback_query_id": callback_query_id}
        if text:
            body["text"] = str(text)
        if show_alert:
            body["show_alert"] = True
        if url:
            body["url"] = str(url)
        if cache_time is not None:
            body["cache_time"] = int(cache_time)
        payload = self._call("answerCallbackQuery", body)
        return self._result_dict(payload)

    def send_checklist(self, *args, **kwargs) -> dict:
        raise TelegramError("sendChecklist is not implemented")

    def set_my_commands(
        self, commands, *, scope=None, language_code=None
    ) -> bool:
        normalized = []
        for item in commands or ():
            if isinstance(item, dict):
                name = str(item.get("command") or "").strip().lstrip("/")
                desc = str(item.get("description") or "").strip()
            else:
                try:
                    name, desc = item
                except (TypeError, ValueError):
                    continue
                name = str(name or "").strip().lstrip("/")
                desc = str(desc or "").strip()
            if not name or not desc:
                continue
            normalized.append(
                {"command": name[:32], "description": desc[:256]}
            )
        body = {"commands": normalized}
        if scope is not None:
            body["scope"] = scope
        if language_code:
            body["language_code"] = language_code
        payload = self._call("setMyCommands", body)
        return bool(payload.get("result", True))

    def get_my_commands(self, *, scope=None, language_code=None) -> list[dict]:
        body = {}
        if scope is not None:
            body["scope"] = scope
        if language_code:
            body["language_code"] = language_code
        payload = self._call("getMyCommands", body)
        result = payload.get("result")
        return result if isinstance(result, list) else []

    def set_chat_menu_button(self, *, chat_id=None, menu_button=None) -> bool:
        body = {}
        if chat_id is not None:
            body["chat_id"] = chat_id
        body["menu_button"] = menu_button or {"type": "commands"}
        payload = self._call("setChatMenuButton", body)
        return bool(payload.get("result", True))

    def get_chat_menu_button(self, *, chat_id=None) -> dict:
        body = {}
        if chat_id is not None:
            body["chat_id"] = chat_id
        payload = self._call("getChatMenuButton", body)
        return self._result_dict(payload)

    def get_webhook_info(self) -> dict:
        payload = self._call("getWebhookInfo", {})
        return self._result_dict(payload)

    def delete_webhook(self, *, drop_pending_updates: bool = False) -> bool:
        body = {}
        if drop_pending_updates:
            body["drop_pending_updates"] = True
        payload = self._call("deleteWebhook", body)
        return bool(payload.get("result", True))

    # --- public API: polling ---------------------------------------------

    def get_updates(
        self,
        offset=None,
        timeout: int = 25,
        allowed_updates=None,
    ) -> list[dict]:
        body = {
            "timeout": timeout,
            "allowed_updates": allowed_updates
            or ["message", "callback_query"],
        }
        if offset is not None:
            body["offset"] = offset
        payload = self._call(
            "getUpdates", body, request_timeout=float(timeout) + 5.0
        )
        result = payload.get("result")
        return result if isinstance(result, list) else []

    def get_me(self) -> dict:
        payload = self._call("getMe", {})
        return self._result_dict(payload)
