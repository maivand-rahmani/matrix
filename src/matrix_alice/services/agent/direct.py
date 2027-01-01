"""Fast direct answer path for simple questions without an agent session."""

from __future__ import annotations

import threading
import time
from datetime import datetime

from ...core.agent.model_policy import choose_direct_model
from ...core.dialogue.answers import AGENT_FAILED_REPLY
from ...core.dialogue.prompts import build_direct_messages
from ...core.text import clean_for_tts
from ...observability import log
from .context import (
    ContextBuilder,
    build_context,
    record_exchange_via,
)


class DirectSpeculation:
    """An in-flight model call started in parallel with Jev classification."""

    def __init__(self, model_key, used_history):
        self.ready = threading.Event()
        self.answer = None
        self.error = None
        self.model_key = model_key
        self.used_history = used_history


class DirectRunner:
    """Answers simple questions via OpenCode Go, falling back to OpenCode."""

    def __init__(
        self,
        client,
        delivery,
        settings,
        fallback_agent=None,
        memory=None,
        preferences=None,
        metrics=None,
        jobs=None,
        context_builder=None,
    ):
        self.client = client
        self.delivery = delivery
        self.settings = settings
        self.fallback_agent = fallback_agent
        self.memory = memory
        self.preferences = preferences
        self.metrics = metrics
        self.jobs = jobs
        self.context_builder = context_builder or ContextBuilder(
            settings=settings, memory=memory, preferences=preferences
        )

    @property
    def available(self):
        return bool(getattr(self.client, "available", False))

    # -- integration helpers ---------------------------------------------

    def _extra_context(self, st, command) -> str:
        return build_context(self.context_builder, st, command)

    def _record_exchange(self, st, command, answer) -> None:
        record_exchange_via(
            self.context_builder, self.memory, st, command, answer
        )

    def _record_metric(self, st, decision, choice, started, ok=True, detail=""):
        if self.metrics is None or started is None:
            return
        try:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            self.metrics.record_answer(
                path="direct",
                user_id=getattr(st, "user_id", ""),
                tier=(decision or {}).get("tier") or "",
                model=getattr(choice, "key", "") if choice is not None else "",
                answer_ms=elapsed_ms,
                ok=bool(ok),
                detail=detail,
            )
        except Exception as exc:
            log("metrics record failed", repr(exc))

    def _finish_job(self, job_id, status, result="", error="") -> None:
        if self.jobs is None or not job_id:
            return
        try:
            self.jobs.finish(job_id, status, result=result, error=error)
        except Exception as exc:
            log("job finish failed", repr(exc))

    # -- direct path -----------------------------------------------------

    def _history_messages(self, st, command, clear_history=False):
        with st.lock:
            if clear_history:
                st.clear_direct_history()
            history = list(st.direct_history)
        now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
        messages = build_direct_messages(command, history=history, now=now)
        extra = self._extra_context(st, command)
        if extra:
            messages[0]["content"] = messages[0]["content"] + "\n" + extra
        return messages, bool(history)

    def speculate(self, st, command, decision=None):
        """Start a direct model call before Jev finishes classification."""
        choice = choose_direct_model(
            decision or {},
            self.settings,
            override=getattr(st, "direct_model_override", None),
        )
        messages, used_history = self._history_messages(st, command)
        spec = DirectSpeculation(choice.key, used_history)
        session_id = f"alice-{st.user_id}"

        def run_speculation():
            try:
                spec.answer = self.client.chat(
                    messages,
                    session_id=session_id,
                    model=choice.model,
                    reasoning_effort=choice.reasoning_effort,
                )
            except Exception as exc:
                spec.error = exc
            finally:
                spec.ready.set()

        threading.Thread(target=run_speculation, daemon=True).start()
        return spec

    def start(
        self,
        st,
        command,
        out,
        inline_claimed,
        decision=None,
        force_new=False,
        speculation=None,
    ):
        threading.Thread(
            target=self.run,
            args=(st, command, out, inline_claimed, decision, force_new),
            kwargs={"speculation": speculation},
            daemon=True,
        ).start()

    def run(
        self,
        st,
        command,
        out,
        inline_claimed,
        decision=None,
        force_new=False,
        speculation=None,
    ):
        """Runs in a background thread. Owns st.busy. Delivers the answer."""
        decision = decision or {}
        started = time.perf_counter()
        job_id = getattr(st, "current_job_id", "") or ""
        choice = None
        delegated = False
        try:
            choice = choose_direct_model(
                decision,
                self.settings,
                override=getattr(st, "direct_model_override", None),
            )
            if st.cancel:
                self._finish_cancelled(
                    st, out, job_id, decision, choice, started
                )
                return
            history_reset = decision.get("session_action") == "new"
            if history_reset:
                with st.lock:
                    st.clear_direct_history()
            if speculation is not None:
                if speculation.model_key != choice.key:
                    speculation = None
                elif history_reset and speculation.used_history:
                    speculation = None
            if speculation is not None:
                while not speculation.ready.wait(0.05):
                    if st.cancel:
                        self._finish_cancelled(
                            st, out, job_id, decision, choice, started
                        )
                        return
                if speculation.error is not None:
                    raise speculation.error
                raw = speculation.answer
            else:
                messages, _ = self._history_messages(st, command)
                raw = self.client.chat(
                    messages,
                    session_id=f"alice-{st.user_id}",
                    model=choice.model,
                    reasoning_effort=choice.reasoning_effort,
                )
            if st.cancel:
                self._finish_cancelled(
                    st, out, job_id, decision, choice, started
                )
                return
            answer = clean_for_tts((raw or "").strip())
            if not answer:
                raise RuntimeError("empty direct answer")
            with st.lock:
                st.record_direct_exchange(command, answer)
            out.answer = answer
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            log("direct answer", f"{elapsed_ms}ms", choice.key, answer[:200])
            self._finish_job(job_id, "done", result=answer)
            self._record_metric(st, decision, choice, started, ok=True)
            self._record_exchange(st, command, answer)
            self.delivery.deliver_answer(st, answer, inline_claimed)
            out.ready.set()
        except Exception as exc:
            if st.cancel:
                self._finish_cancelled(
                    st, out, job_id, decision, choice, started
                )
                return
            log("direct failed", repr(exc))
            if self.fallback_agent is not None:
                delegated = True
                log("falling back to agent", command[:80])
                if speculation is not None:
                    speculation = None
                self._record_metric(
                    st, decision, choice, started, ok=False, detail="fallback"
                )
                self.fallback_agent.run(
                    st, command, out, inline_claimed, decision, force_new
                )
                return
            out.error = "failed"
            out.ready.set()
            self._finish_job(job_id, "failed", error=str(exc))
            self._record_metric(
                st, decision, choice, started, ok=False, detail="failed"
            )
            self.delivery.deliver_answer(
                st, AGENT_FAILED_REPLY, inline_claimed
            )
        finally:
            with st.lock:
                st.busy = False
                if not delegated:
                    if job_id and getattr(st, "current_job_id", "") == job_id:
                        st.current_job_id = ""
                    st.background_task = False
                    st.silent_progress = False
                    st.force_telegram = False

    def _finish_cancelled(
        self, st, out, job_id="", decision=None, choice=None, started=None
    ):
        log("direct cancelled")
        out.error = "cancelled"
        out.ready.set()
        st.answer_ready = False
        self._finish_job(job_id, "cancelled", error="cancelled")
        self._record_metric(
            st, decision, choice, started, ok=False, detail="cancelled"
        )
