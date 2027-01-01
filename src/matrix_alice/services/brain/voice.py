"""The agent behind the Yandex skill.

A skill has 4.5 seconds to answer and cannot speak unasked, so a quick answer
is returned at once and a slow one is acknowledged, then delivered through the
station (the same route the old pipeline used).
"""

from __future__ import annotations

import threading
import time

from ...core.dialogue import answers
from ...core.dialogue.voice_markup import (
    WORKING_SOUND,
    parse_pronunciations,
    punctuate_lines,
)
from ...core.dialogue.commands import CONTROL_CANCEL, CONTROL_REPEAT, CONTROL_RESET
from ...core.dialogue.models import SpokenReply
from ...core.telegram.formatting import has_markdown, markdown_to_plain
from ...core.text import chunk_text, clean_for_tts, clip_for_dialog
from ...core.text.processing import shorten_for_voice
from ...observability import log
from ..dialogue.line import PART_CHARS
from .agent import BrainReply, BrainRequest, STOPPED_REPLY
from .workspace import VOICE

ACK_REPLY = "Секунду, делаю."
QUEUED_REPLY = "Принято, сделаю следующим."
IN_TELEGRAM = " Подробности в Telegram."
PHONE_ACK_REPLY = "Секунду. Если не успею, пришлю ответ в Telegram."
YES_NO_BUTTONS = ("Да", "Нет")
WORKING_BUTTONS = ("Ответ", "Стоп")
DETAILS_BUTTONS = ("Подробнее",)
ANSWER_IN_SKILL = "\n\nОтветить можно только Алисе, здесь это не сработает."
_STATUS_COMMANDS = {"что ты делаешь", "чем занимаешься", "что сейчас делаешь"}
_DETAILS_COMMANDS = {"подробнее", "подробности", "расскажи подробнее"}
_CORRECTION_PREFIXES = ("поправка", "уточнение")


class VoiceBrain:
    def __init__(
        self, brain, delivery, settings, telegram=None, send_markdown=None, line=None
    ):
        self.brain = brain
        self.delivery = delivery
        self.settings = settings
        self.telegram = telegram
        self.send_markdown = send_markdown
        self.line = line

    def _on_line(self, st) -> bool:
        """An open direct line, on the speaker."""
        return (
            self.line is not None
            and not getattr(st, "on_phone", False)
            and self.line.is_on(st.user_id)
        )

    @property
    def available(self) -> bool:
        return self.brain.available

    def _has_telegram(self) -> bool:
        if self.send_markdown is None:
            return False
        return self.telegram is None or bool(getattr(self.telegram, "available", False))

    def pronunciations(self) -> list:
        workspace = getattr(self.brain, "workspace", None)
        return parse_pronunciations(workspace.read(VOICE)) if workspace else []

    def spoken_form(self, user_id: str, st, text: str) -> str:
        """What to say aloud; long or formatted answers also go to Telegram."""
        limit = self.settings.max_dialog_text
        if len(text) <= limit and not has_markdown(text):
            return clean_for_tts(punctuate_lines(text))
        plain = clean_for_tts(punctuate_lines(markdown_to_plain(text)))
        if self._on_line(st):
            # Nothing is cut short on the line: it is read piece by piece.
            if self.send_markdown is not None and self.send_markdown(user_id, text):
                st.last_full_answer = text
            parts = chunk_text(plain, min(PART_CHARS, limit))
            if parts:
                self.line.keep(user_id, parts[1:])
                return parts[0]
        if self.send_markdown is None or not self.send_markdown(user_id, text):
            return clip_for_dialog(plain, limit)
        st.last_full_answer = text
        return shorten_for_voice(plain, max_chars=400) + IN_TELEGRAM

    def handle(self, conversation, st, command: str, plain: str) -> SpokenReply:
        """Everything a voice request can be, after the dialogue mode words."""
        user_id = st.user_id
        if plain in CONTROL_CANCEL:
            had_work = self.brain.cancel(user_id)
            st.busy = False
            st.closed = not had_work
            if had_work:
                return SpokenReply(STOPPED_REPLY)
            return SpokenReply(answers.NOTHING_TO_CANCEL_REPLY, end_session=True)
        if plain in CONTROL_RESET:
            self.brain.reset(user_id)
            st.busy = False
            st.last_answer = ""
            st.closed = False
            return SpokenReply(answers.NEW_CONVERSATION_REPLY)
        if plain in CONTROL_REPEAT:
            st.answer_ready = False
            return SpokenReply(
                clip_for_dialog(st.last_answer, self.settings.max_dialog_text)
                if st.last_answer
                else answers.NOTHING_TO_REPEAT_REPLY
            )
        if plain in _STATUS_COMMANDS:
            return conversation._status_reply(st)
        if plain in _DETAILS_COMMANDS:
            return conversation._details_reply(user_id, st)
        if plain.startswith(_CORRECTION_PREFIXES):
            correction = command.partition(" ")[2].strip(" :,—-")
            if not correction:
                return SpokenReply(answers.STEER_EMPTY_REPLY)
            if st.busy:
                original = st.current_command
                self.brain.cancel(user_id)
                st.busy = False
                command = f"{original}\nПоправка: {correction}"
            else:
                command = correction
        # Exact personal and settings commands are answered without a model.
        quick = conversation._quick_command(command, plain, user_id, st)
        if quick is not None:
            return quick
        return self.ask(st, command)

    def ask(self, st, command: str) -> SpokenReply:
        user_id = st.user_id
        queued = st.busy
        lock = threading.Lock()
        ready = threading.Event()
        state = {"text": None, "confirm": False, "gave_up": False}
        # A phone cannot be spoken to later: what comes late goes to Telegram.
        # Kept per request, as the next one may come from the speaker.
        phone = bool(getattr(st, "on_phone", False)) and self._has_telegram()

        def on_reply(answer: BrainReply) -> None:
            st.busy = self.brain.queued(user_id) > 0
            st.last_progress = ""
            if answer.cancelled:
                text = ""
            else:
                text = self.spoken_form(user_id, st, answer.text)
            with lock:
                state["text"] = text
                state["confirm"] = answer.needs_confirmation
                late = state["gave_up"]
            ready.set()
            if late and text:
                full = answer.text
                if answer.needs_confirmation and phone:
                    # The question waits in the skill, not in the Telegram chat.
                    full += ANSWER_IN_SKILL
                try:
                    self._deliver_late(st, full, text, phone)
                except Exception as exc:
                    log("voice delivery failed", repr(exc))

        def say(line: str) -> bool:
            if phone and self.send_markdown(user_id, line):
                return True
            if self._on_line(st):
                # The next call back says it; a phrase pushed at the speaker
                # could knock it out of the open conversation.
                st.last_progress = clean_for_tts(markdown_to_plain(line))
                return True
            return bool(self.delivery.tts(clean_for_tts(markdown_to_plain(line))))

        def on_status(line: str) -> None:
            st.last_progress = line + "."

        st.busy = True
        st.closed = False
        st.answer_ready = False
        st.current_command = command
        st.last_full_answer = ""
        st.last_used = time.time()
        model = getattr(st, "direct_model_override", None)
        self.brain.submit(
            BrainRequest(
                user_id=user_id,
                channel="yandex",
                text=command,
                on_reply=on_reply,
                say=say,
                on_status=on_status,
                model=str(getattr(model, "model", "") or ""),
                extra={
                    "task_model": getattr(st, "agent_model_override", None),
                    "task_agent": getattr(st, "agent_override", ""),
                },
            )
        )
        if not queued:
            ready.wait(self.settings.direct_inline_wait_sec)
        with lock:
            text = state["text"]
            if text is None:
                state["gave_up"] = True
        if text == "":
            return SpokenReply(STOPPED_REPLY)
        if text is None:
            reply = QUEUED_REPLY if queued else ACK_REPLY
            if phone and not queued:
                reply = PHONE_ACK_REPLY
            return SpokenReply(
                reply,
                end_session=not st.dialog_mode,
                tts=WORKING_SOUND + reply,
                buttons=WORKING_BUTTONS,
            )
        st.last_answer = text
        buttons = ()
        if state["confirm"]:
            buttons = YES_NO_BUTTONS
        elif st.last_full_answer:
            buttons = DETAILS_BUTTONS
        return SpokenReply(
            clip_for_dialog(text, self.settings.max_dialog_text),
            end_session=not st.dialog_mode,
            buttons=buttons,
        )

    def _deliver_late(self, st, full: str, spoken: str, phone: bool) -> None:
        if phone:
            # Kept so that «ответ» and «повтори» work on the phone too.
            st.last_answer = spoken
            st.answer_ready = True
            # A long answer is already there (see spoken_form).
            if st.last_full_answer == full or self.send_markdown(st.user_id, full):
                return
        flags = getattr(self.delivery, "_preferences_flags", None)
        # Quiet hours and «пиши в телеграм» still hold on the line.
        hushed = any(flags(st.user_id)) if callable(flags) else False
        if not phone and not hushed and self._on_line(st):
            st.last_answer = spoken
            st.answer_ready = True
            if self.line.ring_now(st.user_id):
                return
        self.delivery.deliver_answer(st, spoken, threading.Event())
