import threading
import time
import unittest

from matrix_alice.config import Settings
from matrix_alice.core.dialogue import answers
from matrix_alice.core.dialogue.models import AgentOutcome
from matrix_alice.core.dialogue.prompts import (
    FOLLOWUP_PROMPT,
    NEW_SESSION_PROMPT,
)
from matrix_alice.services.agent.agent import AgentRunner
from matrix_alice.services.agent.progress import ProgressReporter
from matrix_alice.services.dialogue.state import UserState


class FakeOpenCode:
    def __init__(self):
        self.created = 0
        self.created_models = []
        self.models_set = []
        self.prompts = []
        self.waited = []
        self.messages = []
        self.wait_error = None
        self.create_error = None
        self.interrupted = []
        self.deleted = []

    def create_session(self, title, directory, model=None):
        if self.create_error:
            raise self.create_error
        self.created += 1
        self.created_models.append(model)
        return f"sid-{self.created}"

    def set_model(self, sid, model):
        self.models_set.append((sid, model))
        return True

    def delete_session(self, sid):
        self.deleted.append(sid)

    def interrupt(self, sid):
        self.interrupted.append(sid)

    def prompt(self, sid, text):
        self.prompts.append((sid, text))

    def wait(self, sid):
        self.waited.append(sid)
        if self.wait_error:
            raise self.wait_error

    def list_messages(self, sid, limit=30, order="desc", timeout=30):
        return self.messages


class FakeDelivery:
    def __init__(self):
        self.delivered = []

    def deliver_answer(self, st, answer, inline_claimed):
        self.delivered.append((st, answer, inline_claimed))


class FakeProgress:
    def __init__(self):
        self.runs = []

    def run(self, st, sid, command, done, inline_claimed):
        self.runs.append((sid, command))
        done.wait(1)


class AgentRunnerTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings()
        self.opencode = FakeOpenCode()
        self.delivery = FakeDelivery()
        self.progress = FakeProgress()
        self.runner = AgentRunner(
            self.opencode, self.delivery, self.progress, self.settings
        )
        self.st = UserState("user-123456", self.opencode, self.settings)

    def test_success_new_then_followup(self):
        self.opencode.messages = [
            {
                "type": "assistant",
                "content": [{"type": "text", "text": "  Привет, мир!  "}],
            }
        ]
        out = AgentOutcome()
        self.runner.run(
            self.st,
            "скажи привет",
            out,
            threading.Event(),
            {"route": "none"},
        )
        self.assertTrue(out.ready.is_set())
        self.assertEqual(out.answer, "Привет, мир!")
        self.assertIsNone(out.error)
        self.assertFalse(self.st.busy)
        sid, prompt = self.opencode.prompts[0]
        self.assertEqual(sid, "sid-1")
        self.assertEqual(
            prompt,
            NEW_SESSION_PROMPT.format(command="скажи привет")
            + "\nМаршрутизация: серверы и интернет, скорее всего, не нужны; ответь из общих знаний.",
        )
        self.assertEqual(self.delivery.delivered[-1][1], "Привет, мир!")
        self.assertEqual(
            self.opencode.created_models[0].key, "opencode-go/deepseek-v4.1-flash-fast/high"
        )

        out2 = AgentOutcome()
        self.runner.run(self.st, "а ещё?", out2, threading.Event())
        sid2, prompt2 = self.opencode.prompts[1]
        self.assertEqual(sid2, "sid-1")
        self.assertEqual(
            prompt2, FOLLOWUP_PROMPT.format(command="а ещё?")
        )
        self.assertEqual(self.opencode.models_set, [])

    def test_force_new_uses_new_session_prompt(self):
        self.st.session()
        self.opencode.messages = [
            {"type": "assistant", "content": [{"type": "text", "text": "ок"}]}
        ]
        out = AgentOutcome()
        self.runner.run(
            self.st,
            "новая тема",
            out,
            threading.Event(),
            {"session_action": "new"},
            force_new=True,
        )
        sid, prompt = self.opencode.prompts[-1]
        self.assertEqual(sid, "sid-2")
        self.assertTrue(prompt.startswith("Ты — Матрикс"))
        self.assertIn("новая тема", prompt)

    def test_no_answer_drops_session_and_delivers_fallback(self):
        self.opencode.messages = [{"type": "assistant", "error": {"x": 1}}]
        out = AgentOutcome()
        self.runner.run(self.st, "задача", out, threading.Event())
        self.assertEqual(out.answer, answers.AGENT_NO_ANSWER_REPLY)
        self.assertTrue(out.ready.is_set())
        self.assertIsNone(self.st.oc_session)
        self.assertEqual(
            self.delivery.delivered[-1][1], answers.AGENT_NO_ANSWER_REPLY
        )
        self.assertFalse(self.st.busy)

    def test_cancel_interrupts_and_skips_delivery(self):
        self.st.cancel = True
        out = AgentOutcome()
        self.runner.run(self.st, "долгая задача", out, threading.Event())
        self.assertEqual(out.error, "cancelled")
        self.assertTrue(out.ready.is_set())
        self.assertFalse(self.st.answer_ready)
        self.assertEqual(self.opencode.interrupted, ["sid-1"])
        self.assertEqual(self.delivery.delivered, [])
        self.assertFalse(self.st.busy)

    def test_wait_error_still_reads_messages(self):
        self.opencode.wait_error = RuntimeError("timeout")
        self.opencode.messages = [
            {"type": "assistant", "content": [{"type": "text", "text": "готово"}]}
        ]
        out = AgentOutcome()
        self.runner.run(self.st, "задача", out, threading.Event())
        self.assertEqual(out.answer, "готово")
        self.assertEqual(self.delivery.delivered[-1][1], "готово")

    def test_exception_delivers_failure(self):
        self.opencode.create_error = RuntimeError("boom")
        out = AgentOutcome()
        self.runner.run(self.st, "задача", out, threading.Event())
        self.assertEqual(out.error, "failed")
        self.assertTrue(out.ready.is_set())
        self.assertEqual(
            self.delivery.delivered[-1][1], answers.AGENT_FAILED_REPLY
        )
        self.assertFalse(self.st.busy)

    def test_tier_switches_model_on_existing_session(self):
        self.opencode.messages = [
            {"type": "assistant", "content": [{"type": "text", "text": "ок"}]}
        ]
        self.runner.run(
            self.st, "быстро", AgentOutcome(), threading.Event(), {"tier": "quick"}
        )
        self.assertEqual(
            self.opencode.created_models[0].key, "opencode-go/deepseek-v4.1-flash-fast/low"
        )
        self.runner.run(
            self.st, "сложно", AgentOutcome(), threading.Event(), {"tier": "deep"}
        )
        sid, model = self.opencode.models_set[-1]
        self.assertEqual(sid, "sid-1")
        self.assertEqual(
            model.key, "opencode-go/deepseek-v4.1-flash-fast/max"
        )


class FakePreferences:
    def __init__(self, style="", error=None):
        self.style = style
        self.error = error
        self.calls = []

    def style_instruction(self, user_id):
        self.calls.append(user_id)
        if self.error is not None:
            raise self.error
        return self.style


class FakeMemory:
    def __init__(self, context="", record_error=None, summary_error=None):
        self.context = context
        self.context_calls = []
        self.recorded = []
        self.summarized = []
        self.summary_event = threading.Event()
        self.record_error = record_error
        self.summary_error = summary_error

    def context_text(self, user_id, query=""):
        self.context_calls.append((user_id, query))
        return self.context

    def record_exchange(
        self, user_id, user_text, assistant_text, transport="yandex"
    ):
        if self.record_error is not None:
            raise self.record_error
        self.recorded.append(
            {
                "user_id": user_id,
                "user_text": user_text,
                "assistant_text": assistant_text,
                "transport": transport,
            }
        )

    def summarize_if_needed(self, user_id):
        self.summarized.append(user_id)
        self.summary_event.set()
        if self.summary_error is not None:
            raise self.summary_error


class FakeMetrics:
    def __init__(self):
        self.calls = []

    def record_answer(self, path, **kwargs):
        self.calls.append({"path": path, **kwargs})


class FakeJobs:
    def __init__(self):
        self.finished = []

    def finish(self, job_id, status, result="", error=""):
        self.finished.append(
            {
                "job_id": job_id,
                "status": status,
                "result": result,
                "error": error,
            }
        )


class FakeTTSDelivery:
    def __init__(self):
        self.spoken = []

    def tts(self, text):
        self.spoken.append(text)
        return True


class AgentIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings()
        self.opencode = FakeOpenCode()
        self.delivery = FakeDelivery()
        self.progress = FakeProgress()
        self.opencode.messages = [
            {"type": "assistant", "content": [{"type": "text", "text": "ок"}]}
        ]

    def make_runner(self, **deps):
        return AgentRunner(
            self.opencode,
            self.delivery,
            self.progress,
            self.settings,
            **deps,
        )

    def make_state(self):
        return UserState("user-123456", self.opencode, self.settings)

    def test_prompt_includes_style_and_memory_context(self):
        prefs = FakePreferences("Стиль ответа: коротко.")
        memory = FakeMemory("Долгосрочная память:\n- факт")
        runner = self.make_runner(memory=memory, preferences=prefs)
        st = self.make_state()
        out = AgentOutcome()
        runner.run(st, "привет", out, threading.Event(), {})
        prompt = self.opencode.prompts[0][1]
        self.assertEqual(
            prompt,
            NEW_SESSION_PROMPT.format(command="привет")
            + "\n\nСтиль ответа: коротко."
            + "\n\nДолгосрочная память:\n- факт",
        )
        self.assertEqual(prefs.calls, ["user-123456"])
        self.assertEqual(memory.context_calls, [("user-123456", "привет")])
        self.assertEqual(len(memory.recorded), 1)
        self.assertEqual(
            memory.recorded[0],
            {
                "user_id": "user-123456",
                "user_text": "привет",
                "assistant_text": "ок",
                "transport": "yandex",
            },
        )
        self.assertTrue(memory.summary_event.wait(1))
        self.assertEqual(memory.summarized, ["user-123456"])

    def test_memory_records_transport_and_errors_are_nonfatal(self):
        memory = FakeMemory(
            context="", record_error=RuntimeError("memory down")
        )
        prefs = FakePreferences(error=RuntimeError("prefs down"))
        runner = self.make_runner(memory=memory, preferences=prefs)
        st = self.make_state()
        st.transport = "telegram"
        out = AgentOutcome()
        runner.run(st, "привет", out, threading.Event(), {})
        self.assertEqual(out.answer, "ок")
        self.assertEqual(memory.recorded, [])
        self.assertEqual(
            self.opencode.prompts[0][1],
            NEW_SESSION_PROMPT.format(command="привет"),
        )

        memory2 = FakeMemory(summary_error=RuntimeError("summary down"))
        runner2 = self.make_runner(memory=memory2)
        st2 = self.make_state()
        st2.transport = "telegram"
        out2 = AgentOutcome()
        runner2.run(st2, "привет", out2, threading.Event(), {})
        self.assertEqual(memory2.recorded[0]["transport"], "telegram")
        self.assertTrue(memory2.summary_event.wait(1))

    def test_metrics_jobs_and_flag_reset_on_success(self):
        metrics = FakeMetrics()
        jobs = FakeJobs()
        runner = self.make_runner(metrics=metrics, jobs=jobs)
        st = self.make_state()
        st.current_job_id = "7"
        st.background_task = True
        st.silent_progress = True
        st.force_telegram = True
        out = AgentOutcome()
        runner.run(
            st, "задача", out, threading.Event(), {"tier": "deep"}
        )
        self.assertEqual(
            jobs.finished,
            [
                {
                    "job_id": "7",
                    "status": "done",
                    "result": "ок",
                    "error": "",
                }
            ],
        )
        self.assertEqual(len(metrics.calls), 1)
        call = metrics.calls[0]
        self.assertEqual(call["path"], "agent")
        self.assertEqual(call["user_id"], "user-123456")
        self.assertEqual(call["tier"], "deep")
        self.assertEqual(
            call["model"], "opencode-go/deepseek-v4.1-flash-fast/max"
        )
        self.assertTrue(call["ok"])
        self.assertEqual(call["detail"], "")
        self.assertEqual(call["answer_ms"] >= 0, True)
        self.assertEqual(st.current_job_id, "")
        self.assertFalse(st.background_task)
        self.assertFalse(st.silent_progress)
        self.assertFalse(st.force_telegram)

    def test_jobs_metrics_and_flags_on_cancel(self):
        metrics = FakeMetrics()
        jobs = FakeJobs()
        memory = FakeMemory()
        runner = self.make_runner(
            memory=memory, metrics=metrics, jobs=jobs
        )
        st = self.make_state()
        st.current_job_id = "8"
        st.background_task = True
        st.silent_progress = True
        st.force_telegram = True
        st.cancel = True
        out = AgentOutcome()
        runner.run(st, "долгая", out, threading.Event(), {"tier": "quick"})
        self.assertEqual(out.error, "cancelled")
        self.assertEqual(jobs.finished[0]["status"], "cancelled")
        self.assertEqual(metrics.calls[0]["ok"], False)
        self.assertEqual(metrics.calls[0]["detail"], "cancelled")
        self.assertEqual(memory.recorded, [])
        self.assertEqual(st.current_job_id, "")
        self.assertFalse(st.background_task)
        self.assertFalse(st.silent_progress)
        self.assertFalse(st.force_telegram)

    def test_empty_answer_finishes_job_empty_and_skips_memory(self):
        self.opencode.messages = [{"type": "assistant", "error": {"x": 1}}]
        metrics = FakeMetrics()
        jobs = FakeJobs()
        memory = FakeMemory()
        runner = self.make_runner(
            memory=memory, metrics=metrics, jobs=jobs
        )
        st = self.make_state()
        st.current_job_id = "9"
        out = AgentOutcome()
        runner.run(st, "задача", out, threading.Event(), {})
        self.assertEqual(out.answer, answers.AGENT_NO_ANSWER_REPLY)
        self.assertEqual(jobs.finished[0]["status"], "empty")
        self.assertEqual(
            jobs.finished[0]["result"], answers.AGENT_NO_ANSWER_REPLY
        )
        self.assertEqual(metrics.calls[0]["ok"], False)
        self.assertEqual(metrics.calls[0]["detail"], "empty")
        self.assertEqual(memory.recorded, [])
        self.assertEqual(st.current_job_id, "")

    def test_exception_finishes_job_failed_and_metrics(self):
        self.opencode.create_error = RuntimeError("boom")
        metrics = FakeMetrics()
        jobs = FakeJobs()
        runner = self.make_runner(metrics=metrics, jobs=jobs)
        st = self.make_state()
        st.current_job_id = "10"
        st.background_task = True
        out = AgentOutcome()
        runner.run(st, "задача", out, threading.Event(), {})
        self.assertEqual(out.error, "failed")
        self.assertEqual(jobs.finished[0]["status"], "failed")
        self.assertIn("boom", jobs.finished[0]["error"])
        self.assertEqual(metrics.calls[0]["ok"], False)
        self.assertEqual(metrics.calls[0]["detail"], "failed")
        self.assertEqual(st.current_job_id, "")
        self.assertFalse(st.background_task)

    def test_optional_context_builder_is_used(self):
        class FakeBuilder:
            def __init__(self):
                self.context_calls = []
                self.recorded = []

            def extra_context(self, st, command):
                self.context_calls.append((st.user_id, command))
                return "CUSTOM CONTEXT"

            def record_exchange(self, st, command, answer):
                self.recorded.append((st.user_id, command, answer))

        builder = FakeBuilder()
        runner = self.make_runner(context_builder=builder)
        st = self.make_state()
        out = AgentOutcome()
        runner.run(st, "привет", out, threading.Event(), {})
        self.assertEqual(
            self.opencode.prompts[0][1],
            NEW_SESSION_PROMPT.format(command="привет")
            + "\n\nCUSTOM CONTEXT",
        )
        self.assertEqual(builder.context_calls, [("user-123456", "привет")])
        self.assertEqual(
            builder.recorded, [("user-123456", "привет", "ок")]
        )

    def test_context_budget_setting_is_respected(self):
        self.settings = self.settings.with_overrides(
            agent_context_budget_chars=40
        )
        memory = FakeMemory(
            "Память:\n" + "\n".join(f"- факт {i}" for i in range(20))
        )
        runner = self.make_runner(
            memory=memory, preferences=FakePreferences("Коротко.")
        )
        st = self.make_state()
        out = AgentOutcome()
        runner.run(st, "привет", out, threading.Event(), {})
        prefix = NEW_SESSION_PROMPT.format(command="привет") + "\n\n"
        prompt = self.opencode.prompts[0][1]
        self.assertTrue(prompt.startswith(prefix))
        extra = prompt[len(prefix):]
        self.assertLessEqual(len(extra), 40)
        self.assertIn("Коротко.", extra)
        self.assertNotIn("- факт 19", extra)


class ProgressSilentTests(unittest.TestCase):
    def make_reporter(self, silent):
        self.open_code = FakeOpenCode()
        self.delivery = FakeTTSDelivery()
        settings = Settings(
            progress_start_delay=0.0,
            progress_poll=0.01,
            progress_interval=0.0,
        )
        reporter = ProgressReporter(self.open_code, self.delivery, settings)
        st = UserState("u1", self.open_code, settings)
        st.dialog_mode = False
        st.silent_progress = silent
        done = threading.Event()
        inline = threading.Event()
        thread = threading.Thread(
            target=reporter.run,
            args=(st, "sid-1", "задача", done, inline),
            daemon=True,
        )
        thread.start()
        time.sleep(0.05)
        done.set()
        thread.join(timeout=1)
        return st

    def test_silent_progress_updates_status_without_tts(self):
        st = self.make_reporter(True)
        self.assertTrue(st.last_progress)
        self.assertEqual(self.delivery.spoken, [])

    def test_normal_progress_speaks_when_push_mode(self):
        st = self.make_reporter(False)
        self.assertTrue(st.last_progress)
        self.assertTrue(self.delivery.spoken)


if __name__ == "__main__":
    unittest.main()
