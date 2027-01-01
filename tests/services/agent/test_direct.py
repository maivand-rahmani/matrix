import threading
import unittest

from matrix_alice.config import Settings
from matrix_alice.core.dialogue import answers
from matrix_alice.core.dialogue.models import AgentOutcome
from matrix_alice.services.agent.direct import DirectRunner
from matrix_alice.services.dialogue.state import UserState


class FakeGoClient:
    def __init__(self):
        self.available = True
        self.calls = []
        self.answer = "  **Ответ**  простыми словами.  "
        self.error = None

    def chat(
        self,
        messages,
        session_id=None,
        timeout=None,
        model=None,
        reasoning_effort=None,
    ):
        self.calls.append(
            (messages, session_id, model, reasoning_effort)
        )
        if self.error:
            raise self.error
        return self.answer


class FakeDelivery:
    def __init__(self):
        self.delivered = []

    def deliver_answer(self, st, answer, inline_claimed):
        st.last_answer = answer
        st.answer_ready = True
        self.delivered.append((st, answer, inline_claimed))


class FakeAgent:
    def __init__(self):
        self.calls = []

    def run(self, st, command, out, inline_claimed, decision=None, force_new=False):
        self.calls.append((st, command, out, decision, force_new))
        out.answer = "ответ агента"
        out.ready.set()
        st.busy = False


class DirectRunnerTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(direct_history_messages=4)
        self.client = FakeGoClient()
        self.delivery = FakeDelivery()
        self.agent = FakeAgent()
        self.runner = DirectRunner(
            self.client,
            self.delivery,
            self.settings,
            fallback_agent=self.agent,
        )
        self.st = UserState("user-123456", object(), self.settings)
        self.st.busy = True

    def test_success_delivers_and_records_history(self):
        out = AgentOutcome()
        self.runner.run(
            self.st,
            "Почему небо голубое?",
            out,
            threading.Event(),
            {"session_action": "new"},
        )
        self.assertTrue(out.ready.is_set())
        self.assertEqual(out.answer, "Ответ простыми словами.")
        self.assertIsNone(out.error)
        self.assertFalse(self.st.busy)
        messages, session_id, model, effort = self.client.calls[0]
        self.assertEqual(session_id, "alice-user-123456")
        self.assertEqual(model, "deepseek-v4.1-flash-fast")
        self.assertEqual(effort, "low")
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(
            messages[-1],
            {"role": "user", "content": "Почему небо голубое?"},
        )
        self.assertEqual(len(self.st.direct_history), 2)
        self.assertEqual(self.st.direct_history[-1]["content"], out.answer)
        self.assertEqual(self.delivery.delivered[-1][1], out.answer)
        self.assertEqual(self.agent.calls, [])

    def test_history_is_sent_and_trimmed(self):
        self.runner.run(
            self.st, "первый", AgentOutcome(), threading.Event()
        )
        self.runner.run(
            self.st, "второй", AgentOutcome(), threading.Event()
        )
        messages = self.client.calls[-1][0]
        # system + previous user/assistant + new user
        self.assertEqual(
            [m["content"] for m in messages[1:-1]],
            ["первый", "Ответ простыми словами."],
        )
        self.assertEqual(len(self.st.direct_history), 4)
        self.assertEqual(self.st.direct_history[0]["content"], "первый")
        self.assertEqual(self.st.direct_history[-2]["content"], "второй")

        self.runner.run(
            self.st,
            "новая тема",
            AgentOutcome(),
            threading.Event(),
            {"session_action": "new"},
        )
        messages = self.client.calls[-1][0]
        self.assertEqual(messages[-1]["content"], "новая тема")
        self.assertEqual(len(messages), 2)

    def test_failure_falls_back_to_agent(self):
        self.client.error = RuntimeError("boom")
        out = AgentOutcome()
        self.runner.run(
            self.st, "задача", out, threading.Event(), {"route": "none"}
        )
        self.assertEqual(out.answer, "ответ агента")
        self.assertEqual(len(self.agent.calls), 1)
        self.assertEqual(self.delivery.delivered, [])
        self.assertFalse(self.st.busy)

    def test_failure_without_fallback_delivers_error(self):
        self.client.error = RuntimeError("boom")
        runner = DirectRunner(self.client, self.delivery, self.settings)
        out = AgentOutcome()
        runner.run(self.st, "вопрос", out, threading.Event())
        self.assertEqual(out.error, "failed")
        self.assertEqual(
            self.delivery.delivered[-1][1], answers.AGENT_FAILED_REPLY
        )
        self.assertFalse(self.st.busy)

    def test_cancel_discards_answer(self):
        self.st.cancel = True
        out = AgentOutcome()
        self.runner.run(self.st, "вопрос", out, threading.Event())
        self.assertEqual(out.error, "cancelled")
        self.assertTrue(out.ready.is_set())
        self.assertEqual(self.delivery.delivered, [])
        self.assertFalse(self.st.busy)
        self.assertEqual(self.client.calls, [])

    def test_empty_answer_falls_back(self):
        self.client.answer = "   "
        out = AgentOutcome()
        self.runner.run(self.st, "вопрос", out, threading.Event())
        self.assertEqual(len(self.agent.calls), 1)
        self.assertEqual(out.answer, "ответ агента")

    def test_deep_tier_uses_stronger_model_and_effort(self):
        out = AgentOutcome()
        self.runner.run(
            self.st,
            "сложный вопрос",
            out,
            threading.Event(),
            {"tier": "deep"},
        )
        _, _, model, effort = self.client.calls[-1]
        self.assertEqual(model, "deepseek-v4.1-flash")
        self.assertEqual(effort, "high")

    def test_speculation_result_is_reused_without_second_call(self):
        spec = self.runner.speculate(self.st, "Почему небо голубое?")
        out = AgentOutcome()
        self.runner.run(
            self.st,
            "Почему небо голубое?",
            out,
            threading.Event(),
            {"tier": "quick"},
            speculation=spec,
        )
        self.assertEqual(len(self.client.calls), 1)
        self.assertEqual(out.answer, "Ответ простыми словами.")
        self.assertEqual(self.delivery.delivered[-1][1], out.answer)

    def test_speculation_discarded_for_deep_tier(self):
        spec = self.runner.speculate(self.st, "сложный вопрос")
        while not spec.ready.wait(0.05):
            pass
        out = AgentOutcome()
        self.runner.run(
            self.st,
            "сложный вопрос",
            out,
            threading.Event(),
            {"tier": "deep"},
            speculation=spec,
        )
        self.assertEqual(len(self.client.calls), 2)
        _, _, model, _ = self.client.calls[-1]
        self.assertEqual(model, "deepseek-v4.1-flash")

    def test_speculation_discarded_when_new_session_used_history(self):
        self.runner.run(
            self.st, "первый", AgentOutcome(), threading.Event()
        )
        spec = self.runner.speculate(self.st, "вторая тема")
        self.assertTrue(spec.used_history)
        out = AgentOutcome()
        self.runner.run(
            self.st,
            "вторая тема",
            out,
            threading.Event(),
            {"session_action": "new", "tier": "quick"},
            speculation=spec,
        )
        self.assertEqual(len(self.client.calls), 3)
        messages = self.client.calls[-1][0]
        self.assertEqual(len(messages), 2)


class FakePreferences:
    def __init__(self, style=""):
        self.style = style
        self.calls = []

    def style_instruction(self, user_id):
        self.calls.append(user_id)
        return self.style


class FakeMemory:
    def __init__(self, context=""):
        self.context = context
        self.context_calls = []
        self.recorded = []
        self.summarized = []
        self.summary_event = threading.Event()

    def context_text(self, user_id, query=""):
        self.context_calls.append((user_id, query))
        return self.context

    def record_exchange(
        self, user_id, user_text, assistant_text, transport="yandex"
    ):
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


class DirectIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(direct_history_messages=4)
        self.client = FakeGoClient()
        self.delivery = FakeDelivery()
        self.agent = FakeAgent()
        self.st = UserState("user-123456", object(), self.settings)
        self.st.busy = True

    def make_runner(self, **deps):
        return DirectRunner(
            self.client,
            self.delivery,
            self.settings,
            fallback_agent=self.agent,
            **deps,
        )

    def test_prompt_enrichment_and_memory_recording(self):
        prefs = FakePreferences("Стиль ответа: коротко.")
        memory = FakeMemory("Память: любит чай")
        runner = self.make_runner(memory=memory, preferences=prefs)
        out = AgentOutcome()
        runner.run(
            self.st,
            "вопрос",
            out,
            threading.Event(),
            {"tier": "quick"},
        )
        messages = self.client.calls[-1][0]
        system = messages[0]["content"]
        self.assertTrue(system.startswith("Ты — Матрикс"))
        self.assertIn("Сейчас:", system)
        self.assertTrue(
            system.endswith(
                "\nСтиль ответа: коротко.\n\nПамять: любит чай"
            )
        )
        self.assertEqual(
            messages[-1], {"role": "user", "content": "вопрос"}
        )
        self.assertEqual(prefs.calls, ["user-123456"])
        self.assertEqual(memory.context_calls, [("user-123456", "вопрос")])
        self.assertEqual(
            memory.recorded,
            [
                {
                    "user_id": "user-123456",
                    "user_text": "вопрос",
                    "assistant_text": out.answer,
                    "transport": "yandex",
                }
            ],
        )
        self.assertTrue(memory.summary_event.wait(1))
        self.assertEqual(memory.summarized, ["user-123456"])

    def test_speculation_uses_same_enriched_context(self):
        prefs = FakePreferences("Стиль ответа: подробно.")
        memory = FakeMemory("Память: контекст")
        runner = self.make_runner(memory=memory, preferences=prefs)
        spec = runner.speculate(self.st, "вопрос", {"tier": "quick"})
        self.assertTrue(spec.ready.wait(1))
        system = self.client.calls[-1][0][0]["content"]
        self.assertTrue(
            system.endswith("\nСтиль ответа: подробно.\n\nПамять: контекст")
        )

    def test_memory_records_telegram_transport(self):
        memory = FakeMemory()
        runner = self.make_runner(memory=memory)
        self.st.transport = "telegram"
        out = AgentOutcome()
        runner.run(self.st, "вопрос", out, threading.Event(), {})
        self.assertEqual(memory.recorded[0]["transport"], "telegram")
        self.assertTrue(memory.summary_event.wait(1))

    def test_metrics_jobs_and_flags_on_success(self):
        metrics = FakeMetrics()
        jobs = FakeJobs()
        runner = self.make_runner(metrics=metrics, jobs=jobs)
        self.st.current_job_id = "5"
        self.st.background_task = True
        self.st.silent_progress = True
        self.st.force_telegram = True
        out = AgentOutcome()
        runner.run(
            self.st,
            "вопрос",
            out,
            threading.Event(),
            {"tier": "quick"},
        )
        self.assertEqual(
            jobs.finished,
            [
                {
                    "job_id": "5",
                    "status": "done",
                    "result": out.answer,
                    "error": "",
                }
            ],
        )
        self.assertEqual(len(metrics.calls), 1)
        call = metrics.calls[0]
        self.assertEqual(call["path"], "direct")
        self.assertEqual(call["user_id"], "user-123456")
        self.assertEqual(call["tier"], "quick")
        self.assertEqual(call["model"], "deepseek-v4.1-flash-fast/low")
        self.assertTrue(call["ok"])
        self.assertEqual(call["detail"], "")
        self.assertTrue(call["answer_ms"] >= 0)
        self.assertEqual(self.st.current_job_id, "")
        self.assertFalse(self.st.background_task)
        self.assertFalse(self.st.silent_progress)
        self.assertFalse(self.st.force_telegram)

    def test_fallback_to_agent_does_not_finish_job(self):
        self.client.error = RuntimeError("boom")
        jobs = FakeJobs()
        metrics = FakeMetrics()
        memory = FakeMemory()
        runner = self.make_runner(
            memory=memory, metrics=metrics, jobs=jobs
        )
        self.st.current_job_id = "6"
        out = AgentOutcome()
        runner.run(
            self.st, "задача", out, threading.Event(), {"tier": "quick"}
        )
        self.assertEqual(len(self.agent.calls), 1)
        self.assertEqual(self.agent.calls[0][0].current_job_id, "6")
        self.assertEqual(jobs.finished, [])
        self.assertEqual(memory.recorded, [])
        self.assertEqual(metrics.calls[0]["path"], "direct")
        self.assertFalse(metrics.calls[0]["ok"])
        self.assertEqual(metrics.calls[0]["detail"], "fallback")
        self.assertFalse(self.st.busy)

    def test_cancel_finishes_job_cancelled_and_resets_flags(self):
        self.st.cancel = True
        self.st.current_job_id = "11"
        self.st.background_task = True
        self.st.silent_progress = True
        self.st.force_telegram = True
        jobs = FakeJobs()
        metrics = FakeMetrics()
        runner = self.make_runner(metrics=metrics, jobs=jobs)
        out = AgentOutcome()
        runner.run(self.st, "вопрос", out, threading.Event(), {})
        self.assertEqual(out.error, "cancelled")
        self.assertEqual(jobs.finished[0]["status"], "cancelled")
        self.assertEqual(metrics.calls[0]["ok"], False)
        self.assertEqual(metrics.calls[0]["detail"], "cancelled")
        self.assertEqual(self.st.current_job_id, "")
        self.assertFalse(self.st.background_task)
        self.assertFalse(self.st.silent_progress)
        self.assertFalse(self.st.force_telegram)

    def test_failure_without_fallback_finishes_job_failed(self):
        self.client.error = RuntimeError("boom")
        jobs = FakeJobs()
        metrics = FakeMetrics()
        runner = DirectRunner(
            self.client,
            self.delivery,
            self.settings,
            metrics=metrics,
            jobs=jobs,
        )
        self.st.current_job_id = "12"
        self.st.background_task = True
        out = AgentOutcome()
        runner.run(self.st, "вопрос", out, threading.Event(), {})
        self.assertEqual(out.error, "failed")
        self.assertEqual(jobs.finished[0]["status"], "failed")
        self.assertIn("boom", jobs.finished[0]["error"])
        self.assertEqual(metrics.calls[0]["path"], "direct")
        self.assertFalse(metrics.calls[0]["ok"])
        self.assertEqual(metrics.calls[0]["detail"], "failed")
        self.assertEqual(
            self.delivery.delivered[-1][1], answers.AGENT_FAILED_REPLY
        )
        self.assertEqual(self.st.current_job_id, "")
        self.assertFalse(self.st.background_task)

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
        out = AgentOutcome()
        runner.run(
            self.st,
            "вопрос",
            out,
            threading.Event(),
            {"tier": "quick"},
        )
        system = self.client.calls[-1][0][0]["content"]
        self.assertTrue(system.endswith("\nCUSTOM CONTEXT"))
        self.assertEqual(
            builder.context_calls, [("user-123456", "вопрос")]
        )
        self.assertEqual(
            builder.recorded,
            [("user-123456", "вопрос", out.answer)],
        )


if __name__ == "__main__":
    unittest.main()
