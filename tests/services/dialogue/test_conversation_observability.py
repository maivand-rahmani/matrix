import unittest

from matrix_alice.config import Settings
from matrix_alice.core.dialogue.models import IncomingYandexRequest
from matrix_alice.services.dialogue.conversation import ConversationService
from matrix_alice.services.dialogue.state import (
    ProcessedRequestTracker,
    UserRegistry,
)


class FakeOpenCode:
    def create_session(self, title, directory, model=None):
        return "sid-1"

    def delete_session(self, sid):
        pass


class FakeJev:
    def __init__(self):
        self.decision = {}

    def decide(self, text, st):
        return self.decision


class FakeAgent:
    def __init__(self):
        self.calls = []

    def start(self, st, command, out, inline_claimed, decision=None, force_new=False):
        self.calls.append((command, decision))
        st.busy = False


class FakeDirect:
    available = False

    def start(self, *args, **kwargs):
        pass


class FakeJobs:
    def __init__(self):
        self.calls = []

    def format_result(self, job_id, user_id=None):
        self.calls.append((job_id, user_id))
        return f"Задача {job_id}: готово"


class FakeMetrics:
    def __init__(self):
        self.requests = []

    def record_request(self, path, **kwargs):
        self.requests.append((path, kwargs))


class ConversationObservabilityTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(
            inline_wait_sec=0.0,
            direct_inline_wait_sec=0.0,
            risk_policy_enabled=False,
        )
        self.opencode = FakeOpenCode()
        self.registry = UserRegistry(self.opencode, self.settings)
        self.processed = ProcessedRequestTracker()
        self.jev = FakeJev()
        self.agent = FakeAgent()
        self.metrics = FakeMetrics()
        self.conversation = ConversationService(
            self.settings,
            self.registry,
            self.processed,
            self.jev,
            self.agent,
            FakeDirect(),
            metrics=self.metrics,
        )
        self.counter = 0

    def say(self, command):
        self.counter += 1
        return self.conversation.handle_yandex(
            IncomingYandexRequest(
                user_id="u1",
                session_id="s1",
                message_id=self.counter,
                command=command,
                utterance=command,
            )
        )

    def test_task_request_records_request_metric_with_trace(self):
        self.jev.decision = {"tier": "quick"}
        reply = self.say("проверь диск")
        self.assertTrue(reply.text)
        self.assertEqual(len(self.metrics.requests), 1)
        path, kwargs = self.metrics.requests[0]
        self.assertEqual(path, "agent")
        self.assertEqual(kwargs["user_id"], "u1")
        self.assertEqual(kwargs["tier"], "quick")
        self.assertTrue(kwargs["model"])
        self.assertFalse(kwargs["inline"])
        self.assertIn("trace=", kwargs["detail"])

    def test_local_command_does_not_record_llm_request(self):
        self.say("помощь")
        self.assertEqual(self.metrics.requests, [])

    def test_job_result_command(self):
        jobs = FakeJobs()
        self.conversation.jobs = jobs
        reply = self.say("результат задачи 15")
        self.assertEqual(reply.text, "Задача 15: готово")
        self.assertEqual(jobs.calls, [(15, "u1")])
        reply = self.say("покажи результат задачи номер 7")
        self.assertEqual(reply.text, "Задача 7: готово")


if __name__ == "__main__":
    unittest.main()
