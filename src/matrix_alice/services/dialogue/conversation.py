"""Conversation controller: control commands, Jev decisions, agent starts."""

from __future__ import annotations

import re
import threading
import time

from ...core.agent.classifier import heuristic_decision
from ...core.agent.model_policy import choose_agent_model, choose_direct_model
from ...core.agent.routing import should_speculate_direct
from ...core.dialogue import answers
from ...core.dialogue.commands import (
    CONTROL_CANCEL,
    CONTROL_CLOSE,
    CONTROL_CONFIRM,
    CONTROL_CONTINUE,
    CONTROL_DECLINE,
    CONTROL_HELP,
    CONTROL_MODE_DIALOG,
    CONTROL_MODE_PUSH,
    CONTROL_PULL,
    CONTROL_REPEAT,
    CONTROL_RESET,
    normalize_command,
    strip_activation,
)
from ...core.dialogue.decisions import should_answer_directly
from ...core.dialogue.voice_markup import WORKING_SILENCE, WORKING_SOUND
from ...core.dialogue.models import (
    AgentOutcome,
    IncomingYandexRequest,
    PendingConfirmation,
    SpokenReply,
)
from ...core.safety.risk import evaluate_risk
from ...core.text import clip_for_dialog
from ...observability import get_trace_id, log, trace_scope
from .line import (
    EXIT_PHRASES,
    OFF_PHRASES,
    ON_PHRASES,
    PING_WORD,
    THANKS_PHRASES,
)

_STATUS_COMMANDS = {
    "что ты делаешь",
    "чем занимаешься",
    "что сейчас делаешь",
    "что делаешь",
}
_JOBS_STATUS_COMMANDS = {
    "что в работе",
    "какие задачи в работе",
    "что сейчас в работе",
    "список задач",
    "какие задачи сейчас",
}
_WORK_STATUS_COMMANDS = {
    "какие идут работы",
    "какие сейчас идут работы",
    "какие работы идут",
    "какие работы сейчас",
    "что за работы",
    "что за работы идут",
    "какие разработки идут",
    "что в разработке",
    "статус разработки",
    "какие сессии opencode",
    "сессии opencode",
    "что делают сессии",
    "что сейчас делается в opencode",
    "чем занят opencode",
    "какие работы",
}
_WORK_STATUS_RE = re.compile(
    r"\bкакие\b.*\b(?:работы|работ|разработк\w*)\b"
    r"|\bидут\s+работы\b|\bработы\s+идут\b"
    r"|\bчто\s+делается\s+в\s+opencode\b|\bчем\s+занят\s+opencode\b"
    r"|\bстатус\s+разработки\b|\bсессии\s+opencode\b",
    re.IGNORECASE,
)
_DETAILS_COMMANDS = {
    "подробнее",
    "подробности",
    "расскажи подробнее",
}
_MEMORY_CLEAR_COMMANDS = {"очисти память", "забудь все"}
_MEMORY_FACTS_COMMANDS = {
    "что ты помнишь",
    "что ты обо мне знаешь",
    "что ты знаешь обо мне",
    "покажи память",
}
_HISTORY_PREFIXES = (
    "найди в истории ",
    "что я спрашивал про ",
    "что я спрашивал о ",
)
_PREFERENCE_VIEW_COMMANDS = {
    "мои настройки",
    "какие у меня настройки",
    "покажи настройки",
}
_SESSION_SAVE_PREFIXES = ("сохрани сессию как ", "назови сессию ")
_SESSION_CONTINUE_PREFIXES = (
    "продолжи проект ",
    "продолжи сессию ",
    "открой сессию ",
    "вернись к проекту ",
    "вернись к сессии ",
)
_SESSIONS_LIST_COMMANDS = {
    "список сессий",
    "мои сессии",
    "какие сессии сохранены",
}
_DIGEST_COMMANDS = {"утренняя сводка", "вечерняя сводка", "сводка", "мой день"}
_STATS_COMMANDS = {
    "статистика",
    "моя статистика",
    "покажи статистику",
    "статистика запросов",
}
_JOB_RESULT_RE = re.compile(
    r"^(?:покажи\s+)?результат\s+задачи\s+(?:номер\s+|№\s*)?(\d+)$"
)

_BACKGROUND_RE = re.compile(
    r"(?<!\w)(?:в\s+фоновом\s+режиме|в\s+фоне)(?!\w)", re.IGNORECASE
)
_FIRST_TOKEN_RE = re.compile(r"^\s*(\S+)(.*)$", re.S)
_SEPARATOR_CHARS = " \t\r\n:;,.-—–"


def _strip_prefix_raw(raw: str, prefix: str):
    """Return the tail after a case-insensitive prefix, or None."""
    text = raw or ""
    low = text.lower().replace("ё", "е")
    pref = prefix.lower().replace("ё", "е")
    if not low.startswith(pref):
        return None
    return text[len(prefix):].strip(_SEPARATOR_CHARS).strip()


def _strip_word_prefix(raw: str, word: str):
    """Return the tail after a leading word (case/punctuation tolerant)."""
    text = (raw or "").strip()
    match = _FIRST_TOKEN_RE.match(text)
    if match is None:
        return None
    if normalize_command(match.group(1)) != word:
        return None
    return match.group(2).lstrip(_SEPARATOR_CHARS).strip()


def _extract_correction(command: str) -> str:
    text = (command or "").strip()
    match = re.match(r"^\s*([^\s:]+)\s*[:：]?\s*(.*)$", text, re.S)
    if match is None:
        return ""
    return match.group(2).lstrip(_SEPARATOR_CHARS).strip()


def _extract_background_flag(command: str):
    raw = command or ""
    if _BACKGROUND_RE.search(raw) is None:
        return raw, False
    cleaned = _BACKGROUND_RE.sub(" ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"(?<=[,;:])(?:\s*[,;:])+", "", cleaned)
    cleaned = re.sub(r"([,;:])(?=\s*[.!?])", "", cleaned)
    cleaned = re.sub(r"([,.;:!?])(?:\s*\1)+", r"\1", cleaned)
    cleaned = cleaned.strip(" \t\r\n,;:—–-")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned, True


def _format_history_rows(rows) -> str:
    parts: list[str] = []
    for row in list(rows or [])[:3]:
        if isinstance(row, dict):
            role = row.get("role")
            content = row.get("content")
        else:
            role = getattr(row, "role", None)
            content = getattr(row, "content", None)
        content = " ".join(str(content or "").split())
        if not content:
            continue
        if len(content) > 160:
            content = content[:160]
        prefix = "Спрашивал: " if role == "user" else "Отвечал: "
        parts.append(prefix + content)
    return "; ".join(parts)


def _format_stats_summary(summary) -> str:
    summary = summary or {}
    try:
        total = int(summary.get("total") or 0)
    except (TypeError, ValueError):
        total = 0
    try:
        errors = int(summary.get("errors") or 0)
    except (TypeError, ValueError):
        errors = 0
    parts = [f"За неделю: {total} запросов, ошибок {errors}."]
    by_path = summary.get("by_path") or {}
    weighted_total = 0.0
    weighted_count = 0
    for key, label in (("direct", "Прямой путь"), ("agent", "Агент")):
        stats = by_path.get(key) or {}
        if not isinstance(stats, dict):
            continue
        try:
            count = int(stats.get("count") or 0)
        except (TypeError, ValueError):
            count = 0
        if count <= 0:
            continue
        try:
            avg_ms = int(stats.get("avg_ms") or 0)
        except (TypeError, ValueError):
            avg_ms = 0
        parts.append(f"{label}: {count} запросов, в среднем {avg_ms} мс.")
        weighted_total += avg_ms * count
        weighted_count += count
    if weighted_count:
        avg_all = int(round(weighted_total / weighted_count))
        parts.append(f"Среднее время: {avg_all} мс.")
    return " ".join(parts)


class ConversationService:
    """Stateless-ish orchestration for one incoming Yandex request."""

    def __init__(
        self,
        settings,
        registry,
        processed,
        jev,
        agent,
        direct=None,
        *,
        preferences=None,
        personal=None,
        memory=None,
        metrics=None,
        digest=None,
        jobs=None,
        notifications=None,
        work_monitor=None,
        identity=None,
        audit=None,
        agent_settings=None,
        voice_brain=None,
        line=None,
        always_on=None,
    ):
        self.settings = settings
        self.registry = registry
        self.processed = processed
        self.jev = jev
        self.agent = agent
        self.direct = direct
        self.preferences = preferences
        self.personal = personal
        self.memory = memory
        self.metrics = metrics
        self.digest = digest
        self.jobs = jobs
        self.notifications = notifications
        self.work_monitor = work_monitor
        self.identity = identity
        self.audit = audit
        self.agent_settings = agent_settings
        self.voice_brain = voice_brain
        self.line = line
        self.always_on = always_on

    # -- the direct line ---------------------------------------------------

    def _line_ping(self, st, request) -> SpokenReply:
        """The server called the skill back: say what is new, or just listen."""
        line, user_id = self.line, st.user_id
        limit = self.settings.max_dialog_text
        quiet = SpokenReply(
            answers.LINE_LISTEN_TEXT, end_session=False, tts=WORKING_SOUND
        )
        if request.new_session:
            # The person had left the skill. An answer they wait for is still
            # read; there is no reason to open it again just to listen.
            log("line ping opened a new session")
            line.set(user_id, None)
            if st.answer_ready and st.last_answer:
                st.answer_ready = False
                return SpokenReply(clip_for_dialog(st.last_answer, limit))
            return SpokenReply(
                answers.LINE_LISTEN_TEXT, end_session=True, tts=WORKING_SOUND
            )
        if not line.is_on(user_id):
            return quiet
        if st.answer_ready and st.last_answer:
            st.answer_ready = False
            text = clip_for_dialog(st.last_answer, limit)
        else:
            text = line.next_part(user_id)
        if text:
            line.after(user_id, text, busy=st.busy)
            return SpokenReply(text, end_session=False)
        if st.busy:
            text = answers.STILL_WORKING_TEMPLATE.format(
                status=st.last_progress or ""
            ).strip()
            line.after(user_id, text, busy=True)
            return SpokenReply(text, end_session=False)
        line.after(user_id, "")
        return quiet

    def _line_words(self, st, request, plain) -> SpokenReply | None:
        """Opening, closing and hanging up; None for everything else."""
        line, user_id = self.line, st.user_id
        if plain in ON_PHRASES:
            if request.on_phone or not getattr(line, "available", True):
                return SpokenReply(answers.LINE_NO_SPEAKER_REPLY, end_session=False)
            line.set(user_id, True)
            st.dialog_mode = True
            st.closed = False
            return SpokenReply(answers.LINE_ON_REPLY, end_session=False)
        if request.on_phone or not line.is_on(user_id):
            return None
        if plain in OFF_PHRASES:
            line.set(user_id, False)
            return SpokenReply(answers.LINE_OFF_REPLY, end_session=False)
        if plain in CONTROL_MODE_PUSH:
            line.set(user_id, None)
            return None
        if plain in THANKS_PHRASES:
            return SpokenReply(answers.LINE_THANKS_REPLY, end_session=False)
        # Work or a question waiting for a yes: «стоп» is about that, not the line.
        open_work = bool(st.busy or st.pending) or (
            self._brain_ready()
            and self.voice_brain.brain.waiting_confirmation(user_id)
        )
        if plain in EXIT_PHRASES and not (open_work and plain in CONTROL_CANCEL):
            line.set(user_id, None)
            with st.lock:
                st.answer_ready = False
                st.pending = None
                st.closed = True
            return SpokenReply(answers.CLOSE_REPLY, end_session=True)
        if plain in CONTROL_CANCEL and not open_work:
            return SpokenReply(answers.LINE_STAYING_REPLY, end_session=False)
        return None

    def _on_line(self, st, request, command, plain) -> SpokenReply | None:
        """The whole request while a line is (or is being) opened."""
        line = self.line
        if line is None:
            return None
        if plain == PING_WORD:
            return self._line_ping(st, request)
        if line.is_on(st.user_id) and not request.on_phone and line.echo(plain):
            # A command we sent to the speaker landed in the open skill. Leave
            # the skill and send it again, so that Alice herself does it.
            log("line closed to let a speaker command through", plain[:80])
            line.set(st.user_id, None)
            return SpokenReply(
                answers.LINE_LISTEN_TEXT, end_session=True, tts=WORKING_SOUND
            )
        line.heard(st.user_id)
        reply = self._line_words(st, request, plain)
        if reply is None:
            if not line.is_on(st.user_id) or request.on_phone:
                return None
            reply = self._route(st, request, command, plain)
        if not reply.end_session and not request.on_phone:
            line.after(st.user_id, reply.text, busy=st.busy)
        return reply

    def _brain_ready(self):
        return self.voice_brain is not None and self.voice_brain.available

    def _quick_command(self, command, plain, user_id, st) -> SpokenReply | None:
        """Account, settings and personal commands that need no model call."""
        if self.identity is not None:
            try:
                reply = self.identity.handle(
                    command,
                    plain,
                    user_id,
                    channel=getattr(st, "transport", None),
                )
            except Exception as exc:
                log("identity command failed", repr(exc))
                reply = None
            if reply is not None:
                return reply
        reply = self._preferences_reply(command, plain, user_id)
        if reply is not None:
            return reply
        if self.personal is not None:
            try:
                return self.personal.handle(command, user_id)
            except Exception as exc:
                log("personal command failed", repr(exc))
        return None

    def _direct_ready(self):
        return (
            self.settings.direct_enabled
            and self.direct is not None
            and self.direct.available
        )

    # -- voice command helpers -------------------------------------------

    def _status_reply(self, st) -> SpokenReply:
        if st.busy:
            status = st.last_progress or answers.STILL_WORKING_FALLBACK
            return SpokenReply(
                answers.STILL_WORKING_TEMPLATE.format(status=status),
                end_session=False,
            )
        return SpokenReply(answers.IDLE_STATUS_REPLY, end_session=False)

    def _jobs_status_reply(self, user_id, st) -> SpokenReply:
        if self.jobs is not None:
            try:
                text = self.jobs.format_status(
                    user_id,
                    busy=st.busy,
                    progress=st.last_progress,
                    command=st.current_command,
                )
            except Exception as exc:
                log("jobs status failed", repr(exc))
                text = ""
            if text:
                return SpokenReply(
                    clip_for_dialog(text, self.settings.max_dialog_text),
                    end_session=False,
                )
        return self._status_reply(st)

    def _job_result_reply(self, user_id, plain) -> SpokenReply | None:
        match = _JOB_RESULT_RE.match(plain or "")
        if match is None:
            return None
        if self.jobs is None:
            return SpokenReply(
                "Журнал задач сейчас недоступен.", end_session=False
            )
        job_id = int(match.group(1))
        try:
            formatter = getattr(self.jobs, "format_result", None)
            if callable(formatter):
                text = str(formatter(job_id, user_id) or "").strip()
            else:
                lookup = getattr(self.jobs, "lookup_result", None)
                row = lookup(job_id, user_id) if callable(lookup) else None
                text = str(row or "").strip()
        except Exception as exc:
            log("job result lookup failed", repr(exc))
            text = ""
        if not text:
            text = f"Задача {job_id} не найдена."
        return SpokenReply(
            clip_for_dialog(text, self.settings.max_dialog_text),
            end_session=False,
        )

    def _work_status_reply(self) -> SpokenReply:
        if self.work_monitor is not None:
            try:
                text = self.work_monitor.format_status()
            except Exception as exc:
                log("work status failed", repr(exc))
                text = ""
            if text:
                return SpokenReply(
                    clip_for_dialog(text, self.settings.max_dialog_text),
                    end_session=False,
                )
        return SpokenReply(
            "Не удалось проверить сессии OpenCode: монитор недоступен.",
            end_session=False,
        )

    def _details_reply(self, user_id, st) -> SpokenReply:
        detail = getattr(st, "last_full_answer", "") or ""
        if not detail:
            return SpokenReply(answers.DETAILS_NONE_REPLY, end_session=False)
        notifications = self.notifications
        if notifications is None or not getattr(
            notifications, "available", True
        ):
            return SpokenReply(
                answers.DETAILS_FAILED_REPLY, end_session=False
            )
        try:
            ok = bool(notifications.send(user_id, detail))
        except Exception as exc:
            log("details send failed", repr(exc))
            ok = False
        reply = (
            answers.DETAILS_SENT_REPLY if ok else answers.DETAILS_FAILED_REPLY
        )
        return SpokenReply(reply, end_session=False)

    def _memory_reply(self, command, plain, user_id):
        memory = self.memory
        if memory is None:
            return None
        tail = _strip_word_prefix(command, "запомни")
        if tail is not None:
            if not tail:
                return SpokenReply(
                    answers.MEMORY_REMEMBER_EMPTY_REPLY, end_session=False
                )
            try:
                memory.remember(user_id, tail)
            except Exception as exc:
                log("memory remember failed", repr(exc))
            return SpokenReply(
                answers.MEMORY_REMEMBERED_REPLY, end_session=False
            )
        if plain in _MEMORY_CLEAR_COMMANDS:
            try:
                memory.forget(user_id, None)
            except Exception as exc:
                log("memory clear failed", repr(exc))
            return SpokenReply(answers.MEMORY_CLEARED_REPLY, end_session=False)
        tail = _strip_word_prefix(command, "забудь")
        if tail:
            try:
                count = memory.forget(user_id, tail)
            except Exception as exc:
                log("memory forget failed", repr(exc))
                count = 0
            reply = (
                answers.MEMORY_FORGOT_REPLY
                if count
                else answers.MEMORY_FORGET_NOT_FOUND_REPLY
            )
            return SpokenReply(reply, end_session=False)
        if plain in _MEMORY_FACTS_COMMANDS:
            try:
                text = str(memory.facts_text(user_id) or "").strip()
            except Exception as exc:
                log("memory facts failed", repr(exc))
                text = ""
            if not text:
                return SpokenReply(
                    answers.MEMORY_NOTHING_REPLY, end_session=False
                )
            return SpokenReply(
                clip_for_dialog(
                    answers.MEMORY_LIST_PREFIX + text,
                    self.settings.max_dialog_text,
                ),
                end_session=False,
            )
        for prefix in _HISTORY_PREFIXES:
            query = _strip_prefix_raw(command, prefix)
            if query is None:
                continue
            try:
                rows = memory.find_history(user_id, query) or []
            except Exception as exc:
                log("memory history failed", repr(exc))
                rows = []
            formatted = _format_history_rows(rows)
            if not formatted:
                return SpokenReply(
                    answers.HISTORY_EMPTY_REPLY, end_session=False
                )
            return SpokenReply(
                clip_for_dialog(formatted, self.settings.max_dialog_text),
                end_session=False,
            )
        return None

    def _preferences_reply(self, command, plain, user_id):
        prefs = self.preferences
        if prefs is None:
            return None
        try:
            reply = prefs.handle(command, plain, user_id)
        except Exception as exc:
            log("preferences command failed", repr(exc))
            reply = None
        if reply is not None:
            return reply
        if plain in _PREFERENCE_VIEW_COMMANDS:
            try:
                text = str(prefs.describe(user_id) or "").strip()
            except Exception as exc:
                log("preferences describe failed", repr(exc))
                text = ""
            if text:
                return SpokenReply(
                    clip_for_dialog(text, self.settings.max_dialog_text),
                    end_session=False,
                )
        return None

    def _named_sessions_reply(self, command, plain, user_id, st):
        personal = self.personal
        if personal is None:
            return None
        for prefix in _SESSION_SAVE_PREFIXES:
            name = _strip_prefix_raw(command, prefix)
            if name is None:
                continue
            if not name:
                return SpokenReply(
                    answers.SESSION_NAME_EMPTY_REPLY, end_session=False
                )
            if not st.oc_session:
                return SpokenReply(
                    answers.SESSION_NO_ACTIVE_REPLY, end_session=False
                )
            try:
                personal.save_named_session(user_id, name, st.oc_session)
            except Exception as exc:
                log("save named session failed", repr(exc))
            return SpokenReply(
                answers.SESSION_SAVED_TEMPLATE.format(name=name),
                end_session=False,
            )
        for prefix in _SESSION_CONTINUE_PREFIXES:
            name = _strip_prefix_raw(command, prefix)
            if name is None:
                continue
            if not name:
                return SpokenReply(
                    answers.SESSION_NAME_EMPTY_REPLY, end_session=False
                )
            try:
                record = personal.find_named_session(user_id, name)
            except Exception as exc:
                log("find named session failed", repr(exc))
                record = None
            session_id = ""
            if isinstance(record, dict):
                session_id = str(record.get("session_id") or "")
            elif record is not None:
                session_id = str(getattr(record, "session_id", "") or "")
            if session_id:
                with st.lock:
                    st.oc_session = session_id
                    st.oc_model_key = ""
                    st.last_used = time.time()
                return SpokenReply(
                    answers.SESSION_CONTINUE_TEMPLATE.format(name=name),
                    end_session=False,
                )
            return SpokenReply(
                answers.SESSION_NOT_FOUND_TEMPLATE.format(name=name),
                end_session=False,
            )
        if plain in _SESSIONS_LIST_COMMANDS:
            try:
                rows = personal.list_named_sessions(user_id) or []
            except Exception as exc:
                log("list named sessions failed", repr(exc))
                rows = []
            names: list[str] = []
            for row in rows:
                if isinstance(row, dict):
                    name = str(row.get("name") or "").strip()
                else:
                    name = str(getattr(row, "name", "") or "").strip()
                if name:
                    names.append(name)
            if not names:
                return SpokenReply(answers.SESSIONS_NONE_REPLY, end_session=False)
            text = answers.SESSIONS_LIST_PREFIX + ", ".join(names) + "."
            return SpokenReply(
                clip_for_dialog(text, self.settings.max_dialog_text),
                end_session=False,
            )
        return None

    def _digest_reply(self, user_id, plain):
        if self.digest is None or plain not in _DIGEST_COMMANDS:
            return None
        period = "evening" if "вечер" in plain else "morning"
        try:
            text = str(self.digest.build(user_id, period) or "").strip()
        except Exception as exc:
            log("digest build failed", repr(exc))
            text = ""
        if not text:
            text = "Не удалось построить сводку."
        return SpokenReply(
            clip_for_dialog(text, self.settings.max_dialog_text),
            end_session=False,
        )

    def _stats_reply(self, plain):
        if self.metrics is None or plain not in _STATS_COMMANDS:
            return None
        try:
            summary = self.metrics.summary(7) or {}
        except Exception as exc:
            log("metrics summary failed", repr(exc))
            summary = {}
        text = _format_stats_summary(summary)
        return SpokenReply(
            clip_for_dialog(text, self.settings.max_dialog_text),
            end_session=False,
        )

    def _request_model_key(self, path, decision):
        try:
            if path == "direct":
                return choose_direct_model(decision or {}, self.settings).key
            return choose_agent_model(decision or {}, self.settings).key
        except Exception:
            return ""

    def _record_request_metric(
        self,
        path,
        *,
        user_id="",
        decision=None,
        inline=False,
        total_ms=0,
        jev_ms=0,
        ok=True,
        detail="",
        trace_id="",
    ):
        if self.metrics is None:
            return
        recorder = getattr(self.metrics, "record_request", None)
        if not callable(recorder):
            return
        try:
            recorder(
                path,
                user_id=str(user_id or ""),
                tier=(decision or {}).get("tier") or "",
                model=self._request_model_key(path, decision),
                inline=bool(inline),
                total_ms=int(total_ms),
                jev_ms=int(jev_ms),
                ok=bool(ok),
                detail=(
                    f"{detail} trace={trace_id}" if detail else f"trace={trace_id}"
                ),
            )
        except Exception as exc:
            log("metrics record_request failed", repr(exc))

    def _audit_event(
        self,
        action,
        *,
        user_id="",
        risk="",
        decision="",
        detail="",
        trace_id=None,
        channel="yandex",
    ):
        audit = self.audit
        if audit is None:
            return
        recorder = getattr(audit, "record", None)
        if not callable(recorder):
            return
        current_trace = get_trace_id() if trace_id is None else trace_id
        try:
            recorder(
                action,
                user_id=str(user_id or ""),
                channel=channel,
                risk=risk,
                decision=decision,
                detail=detail,
                trace_id=current_trace,
            )
        except TypeError:
            try:
                recorder(
                    action=action,
                    user_id=str(user_id or ""),
                    channel=channel,
                    risk=risk,
                    decision=decision,
                    detail=detail,
                    trace_id=current_trace,
                )
            except TypeError:
                try:
                    recorder(
                        action=action,
                        user_id=str(user_id or ""),
                        risk=risk,
                        decision=decision,
                        detail=detail,
                    )
                except Exception as exc:
                    log("audit record failed", repr(exc))
            except Exception as exc:
                log("audit record failed", repr(exc))
        except Exception as exc:
            log("audit record failed", repr(exc))

    # -- steering --------------------------------------------------------

    def _start_steering_followup(
        self, user_id, original, correction
    ) -> None:
        threading.Thread(
            target=self._steering_followup,
            args=(user_id, original, correction),
            daemon=True,
        ).start()

    def _steering_followup(
        self,
        user_id,
        original,
        correction,
        timeout: float = 30.0,
        poll: float = 0.05,
    ):
        st = self.registry.get(user_id)
        deadline = time.time() + float(timeout)
        while True:
            with st.lock:
                if not st.busy:
                    break
            if time.time() >= deadline:
                log("steering followup timeout", user_id)
                return
            time.sleep(poll)
        command = (
            f"{original}\n\nПоправка пользователя: {correction}".strip()
        )
        try:
            self.handle_yandex(
                IncomingYandexRequest(
                    user_id=user_id,
                    session_id=f"steer-{time.time_ns()}",
                    message_id=time.time_ns(),
                    command=command,
                    utterance=command,
                )
            )
        except Exception as exc:
            log("steering followup failed", repr(exc))

    # -- main entry point ------------------------------------------------

    def _adopt_device_id(self, request: IncomingYandexRequest) -> None:
        """Move what was kept per device to the Yandex account, once."""
        adopt = getattr(self.identity, "adopt", None)
        if adopt is None or not request.app_id or request.app_id == request.user_id:
            return
        try:
            if adopt(request.app_id, request.user_id):
                log("device memory moved to the account")
        except Exception as exc:
            log("identity adopt failed", repr(exc))

    def handle_yandex(self, request: IncomingYandexRequest) -> SpokenReply:
        with trace_scope() as trace_id:
            return self._handle_yandex(request, trace_id)

    def _handle_yandex(
        self, request: IncomingYandexRequest, trace_id: str = ""
    ) -> SpokenReply:
        user_id = request.user_id
        command = request.command.strip()
        utterance = request.utterance.strip()

        # Health check from Yandex: {"command": "", "original_utterance": "ping"}
        if not command and utterance.lower() == "ping":
            return SpokenReply(answers.HEALTH_PING_REPLY, end_session=True)

        if not command:
            command = utterance

        if not command:
            # Skill opened with no task — keep dialog open, answer naturally.
            return SpokenReply(answers.EMPTY_REQUEST_REPLY, end_session=False)

        command = strip_activation(command, self.settings.skill_name)
        if not command:
            return SpokenReply(answers.LISTENING_REPLY, end_session=False)

        key = f"{request.session_id}:{request.message_id}"
        if self.processed.already_processed(key):
            log("duplicate ignored", key)
            return SpokenReply(answers.DUPLICATE_REPLY, end_session=False)

        self._adopt_device_id(request)
        st = self.registry.get(user_id)
        st.on_phone = request.on_phone
        if self.agent_settings is not None:
            try:
                self.agent_settings.apply_to_state(st)
            except Exception as exc:
                log("agent settings apply failed", repr(exc))
        plain = normalize_command(command)

        reply = self._always_on_words(user_id, plain)
        if reply is not None:
            return reply
        reply = self._on_line(st, request, command, plain)
        if reply is not None:
            return reply
        return self._route(st, request, command, plain, trace_id)

    def _always_on_words(self, user_id, plain):
        """Handle explicit mode controls before any model or memory work."""
        controls = {
            "включи постоянный режим": "enable",
            "выключи постоянный режим": "disable",
            "приостанови постоянный режим": "pause",
            "возобнови постоянный режим": "resume",
            "статус постоянного режима": "status",
        }
        action = controls.get(plain)
        if action is None:
            return None
        if self.always_on is None:
            return SpokenReply("Настройка постоянного режима недоступна.", end_session=False)
        try:
            operation = getattr(self.always_on, action)
            state = operation() if action == "status" else operation(actor=f"yandex:{user_id}")
        except Exception as exc:
            log("always-on voice control failed", type(exc).__name__)
            return SpokenReply("Не получилось изменить настройку постоянного режима.", end_session=False)
        labels = {"off": "выключена", "on": "включена", "paused": "на паузе"}
        label = labels.get(state.get("mode"), "неизвестна")
        return SpokenReply(
            f"Настройка постоянного режима {label}. "
            "Автоматическое восстановление пока не работает.",
            end_session=False,
        )

    def _route(self, st, request, command, plain, trace_id: str = "") -> SpokenReply:
        user_id = st.user_id
        if plain in CONTROL_HELP:
            return SpokenReply(answers.HELP_TEXT, end_session=False)

        if plain in CONTROL_CONTINUE:
            if st.busy:
                status = st.last_progress or answers.STILL_WORKING_FALLBACK
                return SpokenReply(
                    answers.STILL_WORKING_TEMPLATE.format(status=status),
                    end_session=False,
                )
            if st.answer_ready and st.last_answer:
                st.answer_ready = False
                log("pull answer", st.last_answer[:100])
                return SpokenReply(
                    clip_for_dialog(st.last_answer, self.settings.max_dialog_text),
                    end_session=False,
                )
            return SpokenReply(answers.LISTENING_REPLY, end_session=False)

        if plain in CONTROL_PULL:
            if st.busy:
                status = st.last_progress or answers.STILL_WORKING_FALLBACK
                return SpokenReply(
                    answers.STILL_WORKING_TEMPLATE.format(status=status),
                    end_session=False,
                )
            if st.answer_ready and st.last_answer:
                st.answer_ready = False
                log("pull answer", st.last_answer[:100])
                return SpokenReply(
                    clip_for_dialog(st.last_answer, self.settings.max_dialog_text),
                    end_session=False,
                )
            if st.last_answer:
                return SpokenReply(answers.ANSWER_ALREADY_SPOKEN_REPLY, end_session=False)
            return SpokenReply(answers.NO_ANSWER_YET_REPLY, end_session=False)

        if plain in CONTROL_CLOSE:
            with st.lock:
                st.answer_ready = False
                st.pending = None
                st.closed = True
            return SpokenReply(answers.CLOSE_REPLY, end_session=True)

        if plain in CONTROL_MODE_DIALOG:
            st.dialog_mode = True
            st.closed = False
            return SpokenReply(answers.DIALOG_MODE_ON_REPLY, end_session=False)

        if plain in CONTROL_MODE_PUSH:
            st.dialog_mode = False
            st.closed = True
            return SpokenReply(answers.PUSH_MODE_ON_REPLY, end_session=False)

        # With the agent on, everything else is its job.
        if self._brain_ready():
            return self.voice_brain.handle(self, st, command, plain)

        if st.pending and plain in CONTROL_DECLINE:
            declined = st.pending.command
            with st.lock:
                st.pending = None
                st.closed = False
            self._audit_event(
                "confirmation_declined",
                user_id=user_id,
                detail=str(declined or "")[:300],
            )
            return SpokenReply(answers.DECLINED_REPLY, end_session=False)

        if plain in CONTROL_CANCEL:
            with st.lock:
                if not st.busy:
                    if st.pending:
                        st.pending = None
                        st.closed = False
                        return SpokenReply(
                            answers.CANCELLED_PENDING_REPLY, end_session=False
                        )
                    st.closed = True
                    return SpokenReply(
                        answers.NOTHING_TO_CANCEL_REPLY, end_session=True
                    )
                st.pending = None
                st.cancel = True
                st.answer_ready = False
                st.closed = False
                st.interrupt()
            return SpokenReply(answers.CANCELLING_REPLY, end_session=False)

        if plain in CONTROL_RESET:
            with st.lock:
                if st.busy:
                    return SpokenReply(answers.BUSY_RESET_REPLY, end_session=False)
                st.drop_session()
                st.last_answer = ""
                st.closed = False
            return SpokenReply(answers.NEW_CONVERSATION_REPLY, end_session=False)

        if plain in CONTROL_REPEAT:
            if st.last_answer:
                st.answer_ready = False
                return SpokenReply(
                    clip_for_dialog(st.last_answer, self.settings.max_dialog_text),
                    end_session=False,
                )
            return SpokenReply(answers.NOTHING_TO_REPEAT_REPLY, end_session=False)

        # --- New voice commands (before busy check / Jev) ---------------

        # Busy-agnostic status questions.
        if plain in _STATUS_COMMANDS:
            return self._status_reply(st)

        # Jobs status and result lookup.
        if plain in _JOBS_STATUS_COMMANDS:
            return self._jobs_status_reply(user_id, st)
        job_result_reply = self._job_result_reply(user_id, plain)
        if job_result_reply is not None:
            return job_result_reply

        # OpenCode developer work / sessions status.
        if plain in _WORK_STATUS_COMMANDS or _WORK_STATUS_RE.search(plain):
            return self._work_status_reply()

        # Steering: correction to a running (or last) task.
        if plain.startswith("поправка") or plain.startswith("уточнение"):
            correction = _extract_correction(command)
            if not correction:
                return SpokenReply(answers.STEER_EMPTY_REPLY, end_session=False)
            if st.busy:
                with st.lock:
                    original = st.current_command or ""
                    st.pending = None
                    st.cancel = True
                    st.interrupt()
                self._start_steering_followup(user_id, original, correction)
                return SpokenReply(answers.STEER_ACK_REPLY, end_session=False)
            command = correction
            plain = normalize_command(command)
            if not command or not plain:
                return SpokenReply(
                    answers.EMPTY_REQUEST_REPLY, end_session=False
                )

        # Details of the last long answer via Telegram.
        if plain in _DETAILS_COMMANDS:
            return self._details_reply(user_id, st)

        # Cross-channel profile linking commands.
        if self.identity is not None:
            try:
                reply = self.identity.handle(
                    command,
                    plain,
                    user_id,
                    channel=getattr(st, "transport", None),
                )
            except Exception as exc:
                log("identity command failed", repr(exc))
                reply = None
            if reply is not None:
                return reply

        # Long-term memory commands.
        if self.memory is not None:
            reply = self._memory_reply(command, plain, user_id)
            if reply is not None:
                return reply

        # Dialogue preferences.
        if self.preferences is not None:
            reply = self._preferences_reply(command, plain, user_id)
            if reply is not None:
                return reply

        # Personal data commands (reminders, todos, notes, calendar).
        if self.personal is not None:
            try:
                reply = self.personal.handle(command, user_id)
            except Exception as exc:
                log("personal command failed", repr(exc))
                reply = None
            if reply is not None:
                return reply

        # Named sessions.
        if self.personal is not None:
            reply = self._named_sessions_reply(command, plain, user_id, st)
            if reply is not None:
                return reply

        # Digest.
        if self.digest is not None and plain in _DIGEST_COMMANDS:
            reply = self._digest_reply(user_id, plain)
            if reply is not None:
                return reply

        # Voice stats.
        if self.metrics is not None and plain in _STATS_COMMANDS:
            reply = self._stats_reply(plain)
            if reply is not None:
                return reply

        # Background flag for remaining task commands.
        command, background = _extract_background_flag(command)
        if background:
            if not command.strip():
                return SpokenReply(
                    answers.EMPTY_REQUEST_REPLY, end_session=False
                )
            plain = normalize_command(command)

        # A new command supersedes any pending risky-operation confirmation.
        with st.lock:
            if st.busy:
                return SpokenReply(answers.BUSY_NEW_COMMAND_REPLY, end_session=False)

        request_started = time.perf_counter()
        decision = {}
        confirmed = plain in CONTROL_CONFIRM
        speculation = None
        jev_ms = 0
        if confirmed:
            with st.lock:
                pending = st.pending
                st.pending = None
            if not pending:
                return SpokenReply(answers.NOTHING_TO_CONFIRM_REPLY, end_session=False)
            command = pending.command
            decision = pending.decision or {}
            log("confirmed", command[:100])
            self._audit_event(
                "confirmation_accepted",
                user_id=user_id,
                detail=command[:300],
            )
        else:
            with st.lock:
                st.pending = None
            # Start the direct model call in parallel with Jev classification;
            # its answer is only used if Jev confirms the direct path.
            if self._direct_ready() and should_speculate_direct(command):
                speculate = getattr(self.direct, "speculate", None)
                if speculate is not None:
                    speculation = speculate(st, command)
            jev_started = time.perf_counter()
            decision = self.jev.decide(command, st)
            jev_ms = int((time.perf_counter() - jev_started) * 1000)
            if decision.get("_jev_unavailable"):
                decision = heuristic_decision(command)
                log("jev unavailable, using heuristic decision", command[:100])
            risky_by_jev = (
                self.settings.jev_confirm_risky
                and float(decision.get("risky") or 0.0)
                >= self.settings.jev_risky_threshold
            )
            risk_assessment = None
            if self.settings.risk_policy_enabled:
                risk_assessment = evaluate_risk(command)
            risky_by_policy = bool(
                risk_assessment is not None and risk_assessment.risky
            )
            if risky_by_policy:
                log(
                    "risk policy matched",
                    risk_assessment.reason,
                    command[:100],
                )
            if risky_by_jev or risky_by_policy:
                if risky_by_jev and not risky_by_policy:
                    log("jev marked command risky", command[:100])
                risk_level = (
                    risk_assessment.reason if risky_by_policy else "jev"
                )
                self._audit_event(
                    "risky_confirmation_required",
                    user_id=user_id,
                    risk=risk_level,
                    detail=command[:300],
                )
                with st.lock:
                    st.pending = PendingConfirmation(
                        command=command, decision=decision
                    )
                return SpokenReply(answers.RISKY_CONFIRM_REPLY, end_session=False)

        force_new = (
            decision.get("session_action") == "new" and st.oc_session is not None
        )
        use_direct = (
            not confirmed
            and self._direct_ready()
            and should_answer_directly(
                decision,
                risky_threshold=self.settings.jev_risky_threshold,
            )
        )
        with st.lock:
            if st.busy:
                return SpokenReply(answers.BUSY_NEW_COMMAND_REPLY, end_session=False)
            st.busy = True
            st.cancel = False
            st.answer_ready = False
            st.last_progress = ""
            st.current_command = command
            st.closed = False
            st.last_used = time.time()
            st.background_task = background
            st.silent_progress = background
            st.force_telegram = background
            st.last_full_answer = ""
            st.current_job_id = (
                self.jobs.start(user_id, command, background=background)
                if self.jobs is not None
                else ""
            )

        out = AgentOutcome()
        inline_claimed = threading.Event()
        if use_direct:
            if speculation is not None:
                self.direct.start(
                    st,
                    command,
                    out,
                    inline_claimed,
                    decision,
                    force_new,
                    speculation,
                )
            else:
                self.direct.start(
                    st, command, out, inline_claimed, decision, force_new
                )
        else:
            speculation = None
            self.agent.start(st, command, out, inline_claimed, decision, force_new)

        # Simple questions can answer inline within the Yandex 4.5s budget;
        # long agent tasks always return an acknowledgement immediately.
        inline_wait = (
            self.settings.direct_inline_wait_sec
            if use_direct and st.dialog_mode
            else self.settings.inline_wait_sec
        )
        if background:
            inline_wait = 0.0
        if inline_wait > 0:
            elapsed = time.perf_counter() - request_started
            remaining = max(0.0, inline_wait - elapsed)
            if out.ready.wait(remaining) and out.answer:
                inline_claimed.set()
                st.answer_ready = False
                total_ms = int((time.perf_counter() - request_started) * 1000)
                log(
                    "request timing",
                    "path=direct",
                    "inline=yes",
                    f"jev_ms={jev_ms}",
                    f"total_ms={total_ms}",
                )
                self._record_request_metric(
                    "direct",
                    user_id=user_id,
                    decision=decision,
                    inline=True,
                    total_ms=total_ms,
                    jev_ms=jev_ms,
                    detail="inline",
                    trace_id=trace_id,
                )
                return SpokenReply(
                    clip_for_dialog(out.answer, self.settings.max_dialog_text),
                    end_session=not st.dialog_mode,
                )
            if out.ready.is_set() and out.error == "cancelled":
                total_ms = int((time.perf_counter() - request_started) * 1000)
                self._record_request_metric(
                    "direct",
                    user_id=user_id,
                    decision=decision,
                    inline=True,
                    total_ms=total_ms,
                    jev_ms=jev_ms,
                    ok=False,
                    detail="cancelled",
                    trace_id=trace_id,
                )
                return SpokenReply(answers.CANCELLED_INLINE_REPLY, end_session=False)
            if out.ready.is_set() and out.error:
                total_ms = int((time.perf_counter() - request_started) * 1000)
                self._record_request_metric(
                    "direct",
                    user_id=user_id,
                    decision=decision,
                    inline=True,
                    total_ms=total_ms,
                    jev_ms=jev_ms,
                    ok=False,
                    detail="failed",
                    trace_id=trace_id,
                )
                return SpokenReply(answers.FAILED_INLINE_REPLY, end_session=False)

        # Show a silent pause immediately; the chosen runner delivers the
        # answer in background.
        total_ms = int((time.perf_counter() - request_started) * 1000)
        path = "direct" if use_direct else "agent"
        log(
            "request timing",
            f"path={path}",
            "inline=no",
            f"jev_ms={jev_ms}",
            f"total_ms={total_ms}",
        )
        self._record_request_metric(
            path,
            user_id=user_id,
            decision=decision,
            inline=False,
            total_ms=total_ms,
            jev_ms=jev_ms,
            detail="confirmed" if confirmed else ("background" if background else "async"),
            trace_id=trace_id,
        )
        return SpokenReply(
            answers.LINE_LISTEN_TEXT,
            end_session=not st.dialog_mode,
            tts=WORKING_SILENCE,
        )

    def handle_test(self, data):
        """POST /test: start a task bypassing Yandex Dialogs."""
        with trace_scope():
            return self._handle_test(data)

    def _handle_test(self, data):
        text = (data.get("command") or "").strip()
        if not text:
            return 400, {"error": "empty command"}
        user_id = (data.get("user") or "test").strip() or "test"
        st = self.registry.get(user_id)
        if "dialog" in data:
            st.dialog_mode = bool(data["dialog"])
        if self._brain_ready():
            reply = self.voice_brain.ask(st, text)
            return 200, {
                "status": "started",
                "command": text,
                "user": user_id,
                "execution": "brain",
                "reply": reply.text,
            }
        with st.lock:
            if st.busy:
                return 200, {"status": "busy"}
            st.busy = True
            st.cancel = False
            st.answer_ready = False
            st.last_progress = ""
            st.current_command = text
            st.closed = False
            st.last_used = time.time()
            st.background_task = False
            st.silent_progress = False
            st.force_telegram = False
            st.last_full_answer = ""
            st.current_job_id = (
                self.jobs.start(user_id, text, background=False)
                if self.jobs is not None
                else ""
            )
        decision = data.get("decision") or {}
        force_new = bool(data.get("new_session"))
        use_direct = (
            self._direct_ready()
            and should_answer_directly(
                decision,
                risky_threshold=self.settings.jev_risky_threshold,
            )
        )
        out = AgentOutcome()
        inline_claimed = threading.Event()
        if use_direct:
            self.direct.start(st, text, out, inline_claimed, decision, force_new)
        else:
            self.agent.start(st, text, out, inline_claimed, decision, force_new)
        return 200, {
            "status": "started",
            "command": text,
            "user": user_id,
            "dialog": st.dialog_mode,
            "decision": decision,
            "force_new": force_new,
            "execution": "direct" if use_direct else "agent",
        }

    def handle_jev(self, data):
        """POST /jev: inspect the Jev decision for a command."""
        with trace_scope():
            return self._handle_jev(data)

    def _handle_jev(self, data):
        text = (data.get("command") or "").strip()
        if not text:
            return 400, {"error": "empty command"}
        st = self.registry.get((data.get("user") or "jev-test").strip() or "jev-test")
        return 200, {"decision": self.jev.decide(text, st)}
