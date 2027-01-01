"""Background OpenCode agent run: prompt, wait, extraction, delivery."""

from __future__ import annotations

import json
import threading
import time

from ...core.agent.model_policy import choose_agent_model
from ...core.dialogue.answers import AGENT_FAILED_REPLY, AGENT_NO_ANSWER_REPLY
from ...core.dialogue.decisions import decision_hint
from ...core.dialogue.prompts import build_agent_prompt
from ...core.text import clean_for_tts, extract_answer
from ...observability import log
from .context import (
    ContextBuilder,
    build_context,
    record_exchange_via,
)


class AgentRunner:
    """Owns one agent turn and its progress reporter."""

    def __init__(
        self,
        opencode,
        delivery,
        progress,
        settings,
        memory=None,
        preferences=None,
        metrics=None,
        jobs=None,
        context_builder=None,
    ):
        self.opencode = opencode
        self.delivery = delivery
        self.progress = progress
        self.settings = settings
        self.memory = memory
        self.preferences = preferences
        self.metrics = metrics
        self.jobs = jobs
        self.context_builder = context_builder or ContextBuilder(
            settings=settings, memory=memory, preferences=preferences
        )

    # -- integration helpers ---------------------------------------------

    def _extra_context(self, st, command) -> str:
        return build_context(self.context_builder, st, command)

    def _record_exchange(self, st, command, answer) -> None:
        record_exchange_via(
            self.context_builder, self.memory, st, command, answer
        )

    def _record_metric(self, st, decision, model, elapsed_ms, ok=True, detail=""):
        if self.metrics is None:
            return
        try:
            self.metrics.record_answer(
                path="agent",
                user_id=getattr(st, "user_id", ""),
                tier=(decision or {}).get("tier") or "",
                model=getattr(model, "key", "") if model is not None else "",
                answer_ms=int(elapsed_ms),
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

    # -- runner ----------------------------------------------------------

    def start(self, st, command, out, inline_claimed, decision=None, force_new=False):
        threading.Thread(
            target=self.run,
            args=(st, command, out, inline_claimed, decision, force_new),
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
    ):
        """Runs in a background thread. Owns st.busy. Delivers the answer."""
        done = threading.Event()
        sid = None
        decision = decision or {}
        model = None
        started = time.perf_counter()
        job_id = getattr(st, "current_job_id", "") or ""
        try:
            model = choose_agent_model(
                decision,
                self.settings,
                override=getattr(st, "agent_model_override", None),
            )
            sid, fresh = st.session(
                force_new=force_new,
                model=model,
                agent=getattr(st, "agent_override", "") or "",
            )
            hint = decision_hint(decision)
            prompt = build_agent_prompt(
                command,
                fresh_session=fresh,
                second_ssh=self.settings.second_ssh,
                hint=hint,
            )
            extra = self._extra_context(st, command)
            if extra:
                prompt = prompt + "\n\n" + extra
            reporter = threading.Thread(
                target=self.progress.run,
                args=(st, sid, command, done, inline_claimed),
                daemon=True,
            )
            reporter.start()

            self.opencode.prompt(sid, prompt)

            try:
                self.opencode.wait(sid)
            except Exception as exc:
                log("wait error", exc)
            finally:
                done.set()
                reporter.join(timeout=2)

            if st.cancel:
                log("cancelled", command[:80])
                st.interrupt()
                out.error = "cancelled"
                out.ready.set()
                st.answer_ready = False
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                self._finish_job(job_id, "cancelled", error="cancelled")
                self._record_metric(
                    st, decision, model, elapsed_ms, ok=False, detail="cancelled"
                )
                return

            data = self.opencode.list_messages(
                sid, limit=30, order="desc", timeout=60
            )
            answer = extract_answer(data)
            empty = False
            if not answer:
                err = next(
                    (m.get("error") for m in data if m.get("error")),
                    None,
                )
                log(
                    "no answer",
                    json.dumps(err, ensure_ascii=False)[:400] if err else "empty",
                )
                with st.lock:
                    st.drop_session()
                answer = AGENT_NO_ANSWER_REPLY
                empty = True
            answer = clean_for_tts(answer)
            out.answer = answer
            log("answer", answer[:200])
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            if empty:
                self._finish_job(job_id, "empty", result=answer)
                self._record_metric(
                    st, decision, model, elapsed_ms, ok=False, detail="empty"
                )
            else:
                self._finish_job(job_id, "done", result=answer)
                self._record_metric(
                    st, decision, model, elapsed_ms, ok=True
                )
                self._record_exchange(st, command, answer)
            self.delivery.deliver_answer(st, answer, inline_claimed)
            out.ready.set()
        except Exception as exc:
            log("agent failed", repr(exc))
            done.set()
            out.error = "failed"
            out.ready.set()
            with st.lock:
                st.drop_session()
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            self._finish_job(job_id, "failed", error=str(exc))
            self._record_metric(
                st, decision, model, elapsed_ms, ok=False, detail="failed"
            )
            self.delivery.deliver_answer(st, AGENT_FAILED_REPLY, inline_claimed)
        finally:
            with st.lock:
                st.busy = False
                if job_id and getattr(st, "current_job_id", "") == job_id:
                    st.current_job_id = ""
                st.background_task = False
                st.silent_progress = False
                st.force_telegram = False
