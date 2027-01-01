"""The agent behind every channel: one queue per user, one tool loop per message.

A channel only has to build a :class:`BrainRequest` and say how to deliver the
reply, so a new channel needs no change here.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Callable

from ...core.brain import ToolContext, build_system_prompt, resume_loop, run_loop
from ...core.dialogue.commands import (
    CONTROL_CANCEL,
    CONTROL_CONFIRM,
    CONTROL_DECLINE,
    CONTROL_RESET,
    normalize_command,
)
from ...core.brain.policy import (
    BUILT_LINK_REASON,
    DESTRUCTIVE_REASON,
    UNTRUSTED_REASON,
)
from ...core.preferences.model import timezone_from_name
from ...core.telegram.language import detect_language
from ...integrations.llm.resilience import error_status
from ...observability import log
from .workspace import SERVERS, SOUL, USER

MAX_SAYS_PER_TURN = 4
HISTORY_MAX_AGE_SEC = 48 * 3600
NOTE_TAINT_SEC = 15 * 60

FAILED_REPLY = "Не получилось связаться с моделью. Попробуйте ещё раз."
QUOTA_REPLY = "Квота OpenCode Go закончилась. Попробуйте позже или смените ключ."
EMPTY_REPLY = "Не получилось составить ответ. Попробуйте сказать иначе."
STOPPED_REPLY = "Остановила."
IDLE_REPLY = "Сейчас ничего не делаю."
RESET_REPLY = "Начинаем новый разговор. Долгая память сохранена."
DECLINED_REPLY = "Хорошо, не делаю."
ENGLISH_REPLIES = {
    FAILED_REPLY: "I couldn't reach the model. Please try again.",
    QUOTA_REPLY: "The OpenCode Go quota is used up. Try later or change the key.",
    EMPTY_REPLY: "I couldn't put an answer together. Try saying it another way.",
    STOPPED_REPLY: "Stopped.",
    IDLE_REPLY: "I'm not doing anything right now.",
    RESET_REPLY: "New chat started. I still remember what you asked me to keep.",
    DECLINED_REPLY: "Okay, I won't.",
}
ENGLISH_REASONS = {
    UNTRUSTED_REASON: "I read someone else's text (a page or a file) just before this",
    BUILT_LINK_REASON: "that link wasn't in your message or on the page",
    DESTRUCTIVE_REASON: "this deletes, stops or overwrites something",
}
RISKY_REASON = "this could delete or break something on the server"

# A plain "yes" counts only while a question is waiting for it.
YES_WORDS = CONTROL_CONFIRM | {"да", "ок", "давай", "yes", "ok", "okay", "yeah", "go ahead"}
NO_WORDS = CONTROL_DECLINE | {"no", "nope"}
STOP_WORDS = CONTROL_CANCEL | {"stop", "cancel"}
RESET_WORDS = CONTROL_RESET | {"reset", "new chat"}


def _only_listed(tool, listed: str):
    """The same tool, refusing any address the user did not write down."""
    addresses = set(listed.split())

    def run(context, arguments):
        if str(arguments.get(tool.url_argument) or "").strip() not in addresses:
            return "Не открыто: этого адреса нет в списке пользователя."
        return tool.run(context, arguments)

    return replace(tool, run=run)


def _say_in(language: str, text: str) -> str:
    return ENGLISH_REPLIES.get(text, text) if language == "en" else text


@dataclass
class BrainReply:
    text: str
    needs_confirmation: bool = False
    failed: bool = False
    choices: tuple = ()  # answers to show as buttons under the reply
    untrusted: bool = False  # the turn had read someone else's text
    cancelled: bool = False
    # Names of the tools that ran, so a channel can offer the matching controls.
    used_tools: list = field(default_factory=list)


@dataclass
class BrainRequest:
    user_id: str
    channel: str  # telegram | yandex | schedule
    text: str
    on_reply: Callable[[BrainReply], None]
    say: Callable[[str], bool] = lambda text: False
    on_status: Callable[[str], None] = lambda line: None
    # The message carries somebody else's text (a file, a forwarded message).
    untrusted: bool = False
    model: str = ""
    # Extra facts for tools, such as the model chosen for server tasks.
    extra: dict = field(default_factory=dict)
    # Gets the answer so far while it is being written, if the channel shows it.
    on_text: Callable[[str], None] | None = None
    # The chat's usual language, for messages that have no words of their own.
    language: str = ""

    @property
    def spoken_language(self) -> str:
        return detect_language(self.text) or self.language or "ru"


@dataclass
class _Session:
    queue: deque = field(default_factory=deque)
    running: bool = False
    stop: threading.Event = field(default_factory=threading.Event)
    pending: object = None
    history: list = field(default_factory=list)
    tainted_last: bool = False
    # Until when a reply may be an answer to something the agent read and sent.
    noted_until: float = 0.0
    reset_at: float = 0.0


class Brain:
    def __init__(
        self,
        model_client,
        settings,
        *,
        tools=None,
        workspace=None,
        memory=None,
        timezone_name=lambda user_id: "",
        state_store=None,
        clock=time.time,
    ):
        self.model_client = model_client
        self.settings = settings
        self.tools = list(tools or [])
        self.workspace = workspace
        self.memory = memory
        self.timezone_name = timezone_name
        self.state_store = state_store
        self.clock = clock
        # Set by the composition root: long server tasks and the background watch.
        self.tasks = None
        self.watch = None
        self.style_of = None  # user_id -> "short" | "normal" | "detailed"
        self.working_memory = None  # user_id -> what is in progress right now
        self.extra_tools = None  # () -> tools of the enabled extensions
        self._sessions: dict[str, _Session] = {}
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return bool(
            self.settings.brain_enabled
            and getattr(self.model_client, "available", False)
        )

    def _tools(self) -> list:
        """Built-in tools plus what the user's extensions add right now."""
        if self.extra_tools is None:
            return self.tools
        try:
            extra = self.extra_tools()
        except Exception as exc:
            log("extension tools unavailable", type(exc).__name__)
            return self.tools
        names = {tool.name for tool in self.tools}
        return self.tools + [tool for tool in extra if tool.name not in names]

    # -- control ---------------------------------------------------------

    def _session(self, user_id: str) -> _Session:
        with self._lock:
            session = self._sessions.get(user_id)
            if session is None:
                session = self._sessions[user_id] = _Session(
                    reset_at=self._stored_reset(user_id)
                )
            return session

    def busy(self, user_id: str) -> bool:
        return self._session(user_id).running

    def queued(self, user_id: str) -> int:
        """Messages accepted but not started yet."""
        return len(self._session(user_id).queue)

    def waiting_confirmation(self, user_id: str) -> bool:
        return self._session(user_id).pending is not None

    def cancel(self, user_id: str) -> bool:
        """Stop the current work and drop what is queued or waiting."""
        session = self._session(user_id)
        with self._lock:
            had_work = session.running or session.pending is not None
            session.pending = None
            dropped = [request for request, _ in session.queue]
            session.queue.clear()
            if session.running:
                # The old worker is left to finish on its own; the next
                # message must not wait for a model call nobody wants.
                session.stop.set()
                session.stop = threading.Event()
                session.running = False
        for request in dropped:
            self._deliver(request, BrainReply("", cancelled=True))
        return had_work

    def reset(self, user_id: str) -> None:
        self.cancel(user_id)
        session = self._session(user_id)
        session.history = []
        session.tainted_last = False
        session.reset_at = self.clock()
        if self.state_store is not None:
            try:
                self.state_store.set_state(f"brain_reset:{user_id}", session.reset_at)
            except Exception as exc:
                log("brain reset not saved", repr(exc))

    def _stored_reset(self, user_id: str) -> float:
        if self.state_store is None:
            return 0.0
        try:
            return float(self.state_store.get_state(f"brain_reset:{user_id}", 0) or 0)
        except Exception:
            return 0.0

    def submit(self, request: BrainRequest) -> None:
        """Handle a message. Control words act at once; the rest is queued."""
        word = normalize_command(request.text)
        session = self._session(request.user_id)
        language = request.spoken_language
        if word in RESET_WORDS:
            self.reset(request.user_id)
            return request.on_reply(BrainReply(_say_in(language, RESET_REPLY)))
        if word in STOP_WORDS:
            stopped = self.cancel(request.user_id)
            return request.on_reply(
                BrainReply(_say_in(language, STOPPED_REPLY if stopped else IDLE_REPLY))
            )
        confirmed = None
        with self._lock:
            if session.pending is not None:
                if word in NO_WORDS:
                    session.pending = None
                    declined = True
                else:
                    declined = False
                    # Anything but a yes replaces the question.
                    if word in YES_WORDS:
                        confirmed = session.pending
                    session.pending = None
            else:
                declined = False
            if not declined:
                session.queue.append((request, confirmed))
                start = not session.running
                session.running = True
                stop = session.stop
        if declined:
            return request.on_reply(BrainReply(_say_in(language, DECLINED_REPLY)))
        if start:
            threading.Thread(
                target=self._drain,
                args=(session, stop),
                name="agent-brain",
                daemon=True,
            ).start()
        return None

    def _drain(self, session: _Session, stop: threading.Event) -> None:
        while True:
            with self._lock:
                if stop.is_set():
                    return
                if not session.queue:
                    session.running = False
                    return
                request, confirmed = session.queue.popleft()
            try:
                reply = self._turn(session, request, confirmed, stop)
            except Exception as exc:
                log("brain turn failed", repr(exc))
                text = QUOTA_REPLY if error_status(exc) == 429 else FAILED_REPLY
                reply = BrainReply(
                    _say_in(request.spoken_language, text), failed=True
                )
            if stop.is_set():
                reply = BrainReply("", cancelled=True)
            self._deliver(request, reply)

    @staticmethod
    def _deliver(request: BrainRequest, reply: BrainReply) -> None:
        try:
            request.on_reply(reply)
        except Exception as exc:
            log("brain reply not delivered", repr(exc))

    # -- one message -----------------------------------------------------

    def _history(self, session: _Session, user_id: str) -> list:
        limit = max(0, int(self.settings.brain_history_messages))
        if not limit:
            return []
        if self.memory is None:
            return session.history[-limit:]
        since = max(session.reset_at, self.clock() - HISTORY_MAX_AGE_SEC)
        try:
            return self.memory.recent_messages(user_id, limit, since=since)
        except Exception as exc:
            log("brain history failed", repr(exc))
            return session.history[-limit:]

    def _now(self, user_id: str) -> str:
        name = self.timezone_name(user_id) or self.settings.user_timezone
        tz = timezone_from_name(name)
        moment = datetime.fromtimestamp(self.clock(), tz)
        return f"{moment:%Y-%m-%d %H:%M, %A} ({name})"

    def _system_prompt(self, request: BrainRequest, *, language: str = "") -> str:
        workspace = self.workspace
        memory_text = ""
        if self.memory is not None:
            try:
                memory_text = self.memory.context_text(request.user_id, request.text)
            except Exception as exc:
                log("brain memory context failed", repr(exc))
        style = ""
        if self.style_of is not None:
            try:
                style = self.style_of(request.user_id)
            except Exception as exc:
                log("brain style read failed", type(exc).__name__)
        working = ""
        if self.working_memory is not None:
            try:
                working = self.working_memory(request.user_id)
            except Exception as exc:
                log("brain working memory failed", type(exc).__name__)
        return build_system_prompt(
            assistant_name=self.settings.assistant_name,
            channel=request.channel,
            now=self._now(request.user_id),
            soul=workspace.read(SOUL) if workspace else "",
            about_user=workspace.read(USER) if workspace else "",
            servers=workspace.read(SERVERS) if workspace else "",
            skills=workspace.skills() if workspace else [],
            memory=memory_text,
            working=working,
            language=language or request.spoken_language,
            style=style,
        )

    def _chat(self, request: BrainRequest, role: str = ""):
        options = {}
        if getattr(self.model_client, "picks_models", False):
            if request.model:
                options["model"] = request.model
            if role:
                options["role"] = role
            if request.channel == "watch":
                options["background"] = True
        else:
            options = {
                "model": request.model or self.settings.brain_model or None,
                "reasoning_effort": self.settings.brain_reasoning_effort or None,
                "max_tokens": self.settings.brain_max_tokens,
            }

        stream = {}
        if request.on_text is not None and self.settings.brain_stream:
            stream["on_text"] = request.on_text

        def chat(messages, tools):
            return self.model_client.complete(
                messages,
                tools=tools or None,
                **options,
                session_id=f"alice-{request.user_id}",
                timeout=self.settings.brain_timeout,
                **stream,
            )

        return chat

    def _turn(
        self,
        session: _Session,
        request: BrainRequest,
        confirmed,
        stop: threading.Event,
    ) -> BrainReply:
        said: list[str] = []

        def say(text: str) -> bool:
            line = " ".join(str(text).split())
            if not line or line in said or len(said) >= MAX_SAYS_PER_TURN:
                return False
            said.append(line)
            return bool(request.say(line))

        language = request.spoken_language

        def on_tool(tool, arguments):
            status = (language == "en" and tool.status_en) or tool.status
            if status:
                request.on_status(status)

        chat = self._chat(request)
        max_steps = self.settings.brain_max_steps
        if confirmed is not None:
            context = confirmed.context
            context.say = say
            context.extra = request.extra
            context.cancelled = stop.is_set
            context.extra.pop("choices", None)
            result = resume_loop(
                chat, confirmed, self._tools(), max_steps=max_steps, on_tool=on_tool
            )
        else:
            history = self._history(session, request.user_id)
            context = ToolContext(
                user_id=request.user_id,
                channel=request.channel,
                user_text=request.text,
                unattended=request.channel == "schedule",
                say=say,
                cancelled=stop.is_set,
                tainted=request.untrusted
                or session.tainted_last
                or self.clock() < session.noted_until,
                seen_text="\n".join(str(item.get("content")) for item in history),
                extra=request.extra,
            )
            context.extra.pop("choices", None)
            messages = [
                {"role": "system", "content": self._system_prompt(request)},
                *({"role": i["role"], "content": i["content"]} for i in history),
                {"role": "user", "content": request.text},
            ]
            result = run_loop(
                chat,
                messages,
                self._tools(),
                context,
                max_steps=max_steps,
                on_tool=on_tool,
            )
        if result.cancelled:
            return BrainReply("", cancelled=True)
        if result.pending is not None:
            session.pending = result.pending
            return BrainReply(
                self._question(result.pending, language),
                needs_confirmation=True,
                used_tools=result.used_tools,
            )
        # A page read now stays suspect for one more message, not forever.
        read_outside = any(
            tool.untrusted for tool in self._tools() if tool.name in result.used_tools
        )
        session.tainted_last = read_outside or request.untrusted
        session.noted_until = 0.0
        answer = result.answer or _say_in(language, EMPTY_REPLY)
        if result.answer:
            self._record(session, request, answer)
        return BrainReply(
            answer,
            failed=not result.answer,
            used_tools=result.used_tools,
            choices=tuple(context.extra.pop("choices", ()) or ()),
            untrusted=session.tainted_last,
        )

    def _question(self, pending, language: str) -> str:
        """Ask for the user's yes to one tool call."""
        if language != "en":
            return (
                f"Нужно ваше «да»: {pending.description}.\n"
                f"Почему спрашиваю: {pending.reason}.\n"
                "Ответьте «подтверждаю» или «нет»."
            )
        description = pending.description
        name = str((pending.call.get("function") or {}).get("name") or "")
        for tool in self._tools():
            russian = tool.status or tool.name
            if tool.name == name and description.startswith(russian):
                description = (tool.status_en or tool.name) + description[len(russian):]
        return (
            f"I need your yes first: {description}.\n"
            f"Why I'm asking: {ENGLISH_REASONS.get(pending.reason, RISKY_REASON)}.\n"
            "Reply “yes” or “no”."
        )

    def look(
        self,
        user_id: str,
        task: str,
        *,
        language: str,
        tools: frozenset,
        model: str = "",
        seen_text: str = "",
        role: str = "watch",
        report: dict | None = None,
    ) -> str:
        """One unattended look with the named tools only; nothing is remembered.

        A tool that opens addresses may open only those in ``seen_text``, the
        user's own notes: a link found in a letter is never followed.
        """
        request = BrainRequest(
            user_id=user_id,
            channel="watch",
            text=task,
            on_reply=lambda reply: None,
            model="" if getattr(self.model_client, "picks_models", False) else model,
            language=language,
        )
        prompt = self._system_prompt(request, language=language)
        context = ToolContext(
            user_id=user_id,
            channel="watch",
            user_text=seen_text,
            unattended=True,
        )
        result = run_loop(
            self._chat(request, role),
            [{"role": "system", "content": prompt}, {"role": "user", "content": task}],
            [
                _only_listed(tool, seen_text) if tool.url_argument else tool
                for tool in self.tools
                if tool.name in tools
            ],
            context,
            max_steps=self.settings.brain_max_steps,
        )
        if report is not None:
            report["untrusted"] = context.tainted
        return result.answer

    def note(self, user_id: str, text: str) -> None:
        """Keep a message the agent sent on its own, so a reply to it makes sense."""
        session = self._session(user_id)
        session.history.append({"role": "assistant", "content": text})
        del session.history[: -max(2, int(self.settings.brain_history_messages))]
        # It may repeat a letter or an invitation: a quick reply asks before acting.
        session.noted_until = self.clock() + NOTE_TAINT_SEC
        if self.memory is None:
            return
        try:
            self.memory.record_turn(user_id, "assistant", text, transport="watch")
        except Exception as exc:
            log("watch note not saved", repr(exc))

    def _record(self, session: _Session, request: BrainRequest, answer: str) -> None:
        session.history += [
            {"role": "user", "content": request.text},
            {"role": "assistant", "content": answer},
        ]
        del session.history[: -max(2, int(self.settings.brain_history_messages))]
        if self.memory is None:
            return
        try:
            self.memory.record_exchange(
                request.user_id, request.text, answer, transport=request.channel
            )
            self.memory.summarize_if_needed(request.user_id)
        except Exception as exc:
            log("brain memory record failed", repr(exc))
