"""Data objects exchanged between Telegram update parsing and delivery."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TelegramAttachment:
    """A downloaded or outbound file/voice payload."""

    filename: str = ""
    content: bytes = b""
    mime_type: str = ""
    caption: str = ""
    duration: int | None = None


@dataclass
class TelegramContext:
    """Normalized incoming Telegram action (message or button press)."""

    kind: str = "message"
    chat_id: str = ""
    chat_type: str = "private"
    chat_title: str = ""
    chat_username: str = ""
    user_id: str = ""
    username: str = ""
    sender_name: str = ""
    # The language of the sender's Telegram app, such as "en" or "ru".
    language_code: str = ""
    message_id: int | None = None
    thread_id: int | None = None
    text: str = ""
    caption: str = ""
    surface: str = "telegram_text"
    role: str = ""
    canonical_user_id: str = ""
    update_id: int | None = None
    callback_id: str = ""
    callback_data: str = ""
    # A tap inside a message widget.
    widget_query_id: str = ""
    widget_data: str = ""
    reply_to_message: dict | None = None
    voice: dict | None = None
    photo: list | None = None
    document: dict | None = None
    raw_update: dict | None = None

    @property
    def chat_key(self) -> str:
        return f"tg:{self.chat_id}" if self.chat_id else ""

    @property
    def user_key(self) -> str:
        return f"tg:{self.user_id or self.chat_id}"

    @property
    def is_private(self) -> bool:
        return str(self.chat_type or "private") == "private"


@dataclass
class TelegramReply:
    """Structured response returned by command and callback handlers."""

    text: str = ""
    parse_mode: str | None = None
    buttons: object = None
    reply_markup: object = None
    edit_message_id: int | None = None
    delete_message_id: int | None = None
    edit_text: bool = False
    files: list = field(default_factory=list)
    voice: object | None = None
    disable_notification: bool = False
    reply_to_message_id: int | None = None
    protect_content: bool = False
    rich_html: str | None = None
    toast: str = ""
    show_alert: bool = False
    callback_answer: bool = True
    suppress_reply: bool = False
    handled: bool = True

    def to_dict(self) -> dict:
        data = {
            "text": self.text,
            "buttons": self.buttons,
            "disable_notification": self.disable_notification,
            "parse_mode": self.parse_mode,
        }
        if self.reply_markup is not None:
            data["reply_markup"] = self.reply_markup
        if self.edit_message_id is not None:
            data["edit_message_id"] = self.edit_message_id
        if self.delete_message_id is not None:
            data["delete_message_id"] = self.delete_message_id
        return data
