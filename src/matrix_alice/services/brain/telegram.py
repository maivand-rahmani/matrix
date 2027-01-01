"""The agent in Telegram: typing, a live status line, spoken updates, replies."""

from __future__ import annotations

import random
import threading
import time

from ...core.telegram.formatting import markdown_to_plain
from ...core.telegram.models import TelegramContext, TelegramReply
from ...observability import log
from ..telegram.panels import speaker_rows
from .agent import BrainReply, BrainRequest

TYPING_INTERVAL_SEC = 4.0
DRAFT_INTERVAL_SEC = 1.0
DRAFT_LIMIT = 4096


def chat_context(chat_id: str, thread_id=None) -> TelegramContext:
    """A context for a message the bot sends on its own."""
    return TelegramContext(
        kind="message", chat_id=str(chat_id), user_id=str(chat_id), thread_id=thread_id
    )


class _Progress:
    """"typing…" plus one message that is edited as the work moves on."""

    def __init__(self, client, chat_id, interval: float):
        self.client = client
        self.chat_id = chat_id
        self.interval = interval
        self.message_id = None
        self._draft_id = random.randint(1, 2**31 - 1)
        self._drafted = 0.0
        # Telegram allows drafts in private chats only.
        self._drafts = str(chat_id).isdigit()
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._typing, daemon=True)

    def _call(self, name: str, *args):
        method = getattr(self.client, name, None)
        if not callable(method) or not self.chat_id:
            return None
        try:
            return method(self.chat_id, *args)
        except Exception as exc:
            log("telegram progress failed", name, type(exc).__name__)
            return None

    def _typing(self) -> None:
        while True:
            self._call("send_chat_action", "typing")
            if self._done.wait(self.interval):
                return

    def start(self) -> None:
        self._thread.start()

    def status(self, line: str) -> None:
        text = f"⏳ {line}…"
        if self.message_id is None:
            sent = self._call("send_message", text)
            if isinstance(sent, dict):
                self.message_id = sent.get("message_id")
        else:
            self._call("edit_message_text", self.message_id, text)

    def draft(self, text: str) -> None:
        """Show the answer while it is written; the real message replaces it."""
        now = time.monotonic()
        method = getattr(self.client, "send_message_draft", None)
        if not self._drafts or not callable(method) or self._done.is_set():
            return
        if now - self._drafted < DRAFT_INTERVAL_SEC:
            return
        self._drafted = now
        try:
            # A preview is plain text: bare Markdown marks would show as typed.
            method(self.chat_id, self._draft_id, markdown_to_plain(text)[:DRAFT_LIMIT])
        except Exception as exc:
            self._drafts = False  # this chat or bot cannot: stop asking
            log("telegram draft unavailable", type(exc).__name__)

    def finish(self) -> None:
        self._done.set()
        if self.message_id is not None:
            self._call("delete_message", self.message_id)
            self.message_id = None


class TelegramBrainChannel:
    def __init__(
        self,
        brain,
        responder,
        client=None,
        *,
        voice=None,
        typing_interval: float = TYPING_INTERVAL_SEC,
    ):
        self.brain = brain
        self.responder = responder
        self.client = client
        self.voice = voice
        self.typing_interval = typing_interval
        # Called once an answer is sent, to show a card for what it used.
        self.after_answer = None

    @property
    def available(self) -> bool:
        return self.brain.available

    def _voice_note(self, text: str):
        if self.voice is None or not getattr(self.voice, "tts_configured", False):
            return None
        try:
            payload = self.voice.synthesize_voice(markdown_to_plain(text))
        except Exception as exc:
            log("telegram tts failed", type(exc).__name__)
            return None
        return payload if payload and payload.get("content") else None

    def send(self, chat_id, text: str, *, thread_id=None, spoken=False, buttons=None) -> bool:
        """Send Markdown to a chat, as a voice note too when asked and possible."""
        reply = TelegramReply(text=text, buttons=buttons)
        if spoken:
            reply.voice = self._voice_note(text)
        context = chat_context(chat_id, thread_id)
        return bool(self.responder.deliver(context, reply))

    def handle(
        self,
        context: TelegramContext,
        user_id: str,
        text: str,
        *,
        spoken: bool = False,
        untrusted: bool = False,
        confirm_buttons=lambda: None,
        language: str = "",
        model: str = "",
        extra: dict | None = None,
    ) -> None:
        """Queue one message; everything it produces goes back to this chat."""
        chat_id = context.chat_id or context.user_id
        thread_id = context.thread_id
        progress = _Progress(self.client, chat_id, self.typing_interval)

        def say(line: str) -> bool:
            # With a voice configured the agent really speaks while it works.
            note = self._voice_note(line)
            reply = TelegramReply(text=line, voice=note)
            return bool(
                self.responder.deliver(chat_context(chat_id, thread_id), reply)
            )

        def on_reply(answer: BrainReply) -> None:
            progress.finish()
            if not answer.text:
                return
            buttons = None
            if answer.needs_confirmation:
                buttons = confirm_buttons()
            else:
                # The agent asked something with a few answers: make them tappable.
                prefix = "sayu" if answer.untrusted else "say"
                buttons = [[(c, f"{prefix}:{c}")] for c in answer.choices]
                if "station_command" in answer.used_tools:
                    # The speaker was touched: put its remote under the answer.
                    buttons += speaker_rows(request.spoken_language)
                buttons = buttons or None
            self.send(
                chat_id,
                answer.text,
                thread_id=thread_id,
                spoken=spoken,
                buttons=buttons,
            )
            if self.after_answer is not None and not answer.needs_confirmation:
                try:
                    self.after_answer(context, answer.used_tools, request.extra)
                except Exception as exc:
                    log("telegram card after answer failed", type(exc).__name__)

        streaming = bool(
            getattr(getattr(self.brain, "settings", None), "brain_stream", False)
        )
        request = BrainRequest(
            user_id=user_id,
            channel="telegram",
            text=text,
            on_reply=on_reply,
            say=say,
            on_status=progress.status,
            untrusted=untrusted,
            model=model,
            extra=extra or {},
            on_text=progress.draft if streaming else None,
            language=language,
        )
        progress.start()
        self.brain.submit(request)
