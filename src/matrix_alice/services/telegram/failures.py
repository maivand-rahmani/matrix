"""One message for each failed job, with what broke and buttons to deal with it."""

from __future__ import annotations

import hashlib
import re
import threading
import time

from ...core.safety.redaction import redact_text
from ...core.telegram.callbacks import inline_keyboard
from ...observability import log
from .texts import tr

# More new failures than this at once get one summary instead of a pile.
MAX_SINGLE_REPORTS = 3
DISMISSED = "dismissed"
FAILED = ("failed", "error")
# A finding about a server problem is reused this long, then looked at afresh.
FINDING_KEEP_SEC = 900.0

_REASONS = (
    (r"stale/orphaned|перезапуск", "fail_restart"),
    (r"(?i)timed? ?out|timeout", "fail_timeout"),
    (r"(?i)\b429\b|rate.?limit|quota", "fail_limit"),
    (r"(?i)\b401\b|\b403\b|unauthorized|forbidden|api.?key", "fail_key"),
    (r"(?i)connection|max retries|unreachable|refused|circuit", "fail_connect"),
)


def clip_line(value, limit: int) -> str:
    text = " ".join(redact_text(str(value or "")).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def plain_reason(error, language: str) -> str:
    """The stored error in words a person can use."""
    text = str(error or "")
    for pattern, key in _REASONS:
        if re.search(pattern, text):
            return tr(language, key)
    if text.strip():
        return tr(language, "fail_other", error=clip_line(text, 200))
    return tr(language, "fail_unknown")


def job_buttons(job_id, language: str, *, fix: bool = False) -> list:
    rows = [[(tr(language, "job_fix"), f"job:fix:{job_id}")]] if fix else []
    rows.append(
        [
            (tr(language, "job_retry"), f"job:retry:{job_id}"),
            (tr(language, "job_drop"), f"job:drop:{job_id}"),
        ]
    )
    rows.append([(tr(language, "job_show"), f"job:show:{job_id}")])
    return rows


class FailureReporter:
    def __init__(
        self,
        alerts,
        jobs,
        *,
        doctor=None,
        state=None,
        brain=None,
        language_of=lambda chat_id: "ru",
    ):
        self.alerts = alerts
        self.jobs = jobs
        self.doctor = doctor
        self.state = state
        self.brain = brain
        self.language_of = language_of
        self._memory: dict[str, str] = {}
        # What was already worked out, so a message that could not be sent is
        # not investigated again every minute.
        self._drafts: dict[str, tuple] = {}
        # A task that just failed and the periodic check must not both report it.
        self._lock = threading.Lock()
        # Its own lock: a button press must not wait for a running diagnosis.
        self._proposal_lock = threading.Lock()

    # -- proposed fixes ------------------------------------------------------

    def _propose(self, key: str, task: str) -> None:
        name = f"doctor:fix:{key}"
        self._memory[name] = task
        if self.state is not None:
            try:
                self.state.set_state(name, task)
            except Exception as exc:
                log("proposal not saved", type(exc).__name__)

    def take_proposal(self, key: str) -> str:
        """The work behind a fix button, once: "" when it is gone."""
        name = f"doctor:fix:{key}"
        with self._proposal_lock:
            task = self._memory.get(name)
            if task is None and self.state is not None:
                try:
                    task = self.state.get_state(name)
                except Exception as exc:
                    log("proposal not read", type(exc).__name__)
            if task:
                self._propose(key, "")
            return str(task or "")

    # -- jobs ------------------------------------------------------------------

    def dismiss(self, job_id) -> bool:
        return bool(self.jobs.mark_status(job_id, DISMISSED))

    @staticmethod
    def _key(job: dict) -> str:
        return f"job:{job.get('id')}:{int(float(job.get('finished_at') or 0))}"

    def report_new(self) -> int:
        """Tell about failures nobody has been told about. Returns how many."""
        chat_id = self.alerts.target_chat
        if not chat_id or not self.alerts.allows(chat_id):
            return 0
        with self._lock:
            fresh = [
                job
                for job in self.jobs.failed(limit=50)
                if not self.alerts.was_sent(self._key(job))
            ]
            if len(fresh) > MAX_SINGLE_REPORTS:
                return self._summary(fresh, chat_id)
            return sum(self._report(job, chat_id) for job in reversed(fresh))

    def report_task(self, user_id: str, job_id) -> bool:
        """A task the user asked for just failed. True when they have been told."""
        user_id = str(user_id or "")
        if not user_id.startswith("tg:"):
            return False
        with self._lock:
            job = self.jobs.get(job_id)
            if job is None or job.get("status") not in FAILED:
                return False
            if self.alerts.was_sent(self._key(job)):
                return True
            return self._report(job, user_id[3:], critical=True)

    def _summary(self, jobs: list, chat_id: str) -> int:
        language = self.language_of(chat_id)
        lines = [tr(language, "fail_many", count=len(jobs))]
        lines += [
            f"№{job.get('id')}: {clip_line(job.get('command'), 60)}" for job in jobs[:8]
        ]
        buttons = inline_keyboard(
            [[(tr(language, "job_list"), "p:work"), (tr(language, "job_drop_all"), "job:dropall")]]
        )
        if not self.alerts.send_once(
            self._key(jobs[0]), "\n".join(lines), buttons=buttons, chat_id=chat_id
        ):
            return 0
        for job in jobs[1:]:
            self.alerts.remember_sent(self._key(job))
        return len(jobs)

    def _problem(self, job: dict) -> str:
        return (
            f"Не выполнилась задача №{job.get('id')}.\n"
            f"Просьба: {clip_line(job.get('command'), 600)}\n"
            f"Кто делал: {'OpenCode на сервере' if job.get('kind') == 'agent' else 'сам агент'}\n"
            f"Ошибка: {clip_line(job.get('error') or job.get('result'), 800)}"
        )

    def _report(self, job: dict, chat_id: str, *, critical: bool = False) -> int:
        key = self._key(job)
        if key not in self._drafts:
            self._drafts[key] = self._write(job, chat_id)
        text, buttons, answered = self._drafts[key]
        if not self.alerts.send_once(
            key, text, buttons=buttons, chat_id=chat_id, critical=critical
        ):
            return 0
        del self._drafts[key]
        if answered:
            self.dismiss(job.get("id"))
        if self.brain is not None:
            # So a reply like "почему?" has something to refer to.
            self.brain.note(f"tg:{chat_id}", text[:1500])
        return 1

    def _write(self, job: dict, chat_id: str) -> tuple:
        """``(text, buttons, answered)`` for one failed job."""
        job_id = job.get("id")
        language = self.language_of(chat_id)
        command = clip_line(job.get("command"), 200) or tr(language, "task")
        found = None
        if self.doctor is not None:
            found = self.doctor.diagnose(self._problem(job), language)

        answer = self._second_try(job, found, language)
        if answer:
            text = tr(
                language, "fail_retried",
                id=job_id, command=command, cause=found.cause, answer=answer,
            )
            return text, None, True
        lines = [tr(language, "fail_head", id=job_id, command=command)]
        if found is None:
            lines.append(
                tr(language, "fail_why", cause=plain_reason(job.get("error"), language))
            )
        else:
            lines.append(tr(language, "fail_why", cause=found.cause))
            if found.fix:
                lines.append(tr(language, "fail_todo", fix=found.fix))
            if found.task:
                self._propose(str(job_id), found.task)
                lines.append(tr(language, "fail_button", task=found.task))
        buttons = inline_keyboard(
            job_buttons(job_id, language, fix=bool(found and found.task))
        )
        return "\n\n".join(lines), buttons, False

    def _second_try(self, job: dict, found, language: str) -> str:
        """Only a passing failure of a request that just reads, and with reading tools."""
        if (
            found is None
            or not (found.transient and found.read_only)
            or job.get("kind") == "agent"
        ):
            return ""
        return self.doctor.answer_again(
            str(job.get("user_id") or ""), str(job.get("command") or ""), language
        )

    # -- other problems --------------------------------------------------------

    def investigate(self, message: str):
        """``(text, button rows)`` for a server problem the checks just found."""
        if self.doctor is None:
            return "", []
        language = self.language_of(self.alerts.target_chat)
        kept = self._drafts.get(message)
        if kept is None or time.monotonic() - kept[1] > FINDING_KEEP_SEC:
            found = self.doctor.diagnose(message, language)
            if found is None:
                return "", []
            kept = self._drafts[message] = (found, time.monotonic())
        found = kept[0]
        lines = [tr(language, "fail_why", cause=found.cause)]
        if found.fix:
            lines.append(tr(language, "fail_todo", fix=found.fix))
        rows = []
        if found.task:
            key = "r" + hashlib.sha1(message.encode("utf-8")).hexdigest()[:10]
            self._propose(key, found.task)
            lines.append(tr(language, "fail_button", task=found.task))
            rows = [[(tr(language, "job_fix"), f"job:fix:{key}")]]
        return "\n\n".join(lines), rows
