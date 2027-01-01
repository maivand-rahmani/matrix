"""A failed job: looked into, told once, and handled from the chat."""

import json
import unittest
from types import SimpleNamespace

from matrix_alice.integrations.storage import JobStore
from matrix_alice.services.brain.doctor import NEEDS_ACTION, Doctor, parse_diagnosis
from matrix_alice.services.brain.tasks import Task, TaskRunner
from matrix_alice.services.jobs import JobService
from matrix_alice.services.telegram.failures import FailureReporter, plain_reason
from tests.services.telegram.test_router import RouterFixture


class FakeModel:
    def __init__(self):
        self.calls = []
        self.answer = {
            "cause": "OpenCode не ответил вовремя.",
            "fix": "Перезапустить OpenCode.",
            "task": "Проверь OpenCode и перезапусти его",
            "transient": False,
            "read_only": False,
        }

    def complete(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        return {"role": "assistant", "content": json.dumps(self.answer, ensure_ascii=False)}


class FakeBrain:
    available = True
    memory = None

    def __init__(self):
        self.looks = []
        self.notes = []
        self.look_answer = "Диск занят на 40%."

    def look(self, user_id, task, **kwargs):
        self.looks.append((user_id, task, kwargs))
        return self.look_answer

    def note(self, user_id, text):
        self.notes.append((user_id, text))


class FailureFixture(RouterFixture):
    def setUp(self):
        super().setUp()
        self.job_store = JobStore(self.db)
        self.jobs = JobService(self.settings, self.job_store, recover_on_start=False)
        self.make_router()
        self.model = FakeModel()
        self.brain = FakeBrain()
        self.reporter = self.make_reporter()

    def make_reporter(self, doctor=True):
        reporter = FailureReporter(
            self.alerts,
            self.jobs,
            doctor=Doctor(self.settings, brain=self.brain, model_client=self.model)
            if doctor
            else None,
            brain=self.brain,
        )
        self.router.failures = reporter
        return reporter

    def fail(self, command="проверь диск", error="read timed out", user="tg:100", kind=""):
        job_id = self.jobs.start(user, command, kind=kind)
        self.jobs.finish(job_id, "failed", error=error)
        return job_id

    def status(self, job_id):
        return self.jobs.get(job_id)["status"]

    @staticmethod
    def pressable(markup):
        return [b["callback_data"] for row in markup["inline_keyboard"] for b in row]


class ReportTests(FailureFixture):
    def test_one_message_per_failure_with_cause_and_buttons(self):
        job_id = self.fail()
        self.assertEqual(self.reporter.report_new(), 1)
        for _ in range(5):
            self.clock[0] += 3600
            self.assertEqual(self.reporter.report_new(), 0)
        self.assertEqual(len(self.alerts_sent), 1)
        _chat, text, kwargs = self.alerts_sent[0]
        self.assertIn("проверь диск", text)
        self.assertIn("Почему: OpenCode не ответил вовремя.", text)
        self.assertIn("Проверь OpenCode и перезапусти его", text)
        self.assertEqual(
            self.pressable(kwargs["buttons"]),
            [f"job:{name}:{job_id}" for name in ("fix", "retry", "drop", "show")],
        )
        self.assertEqual(self.brain.notes[0][0], "tg:100")
        # The model only read and answered: it got nothing it could act with.
        self.assertNotIn("tools", self.model.calls[0][1])

        self.fail("вторая")
        self.assertEqual(self.reporter.report_new(), 1)
        self.assertIn("вторая", self.alerts_sent[-1][1])

    def test_without_the_agent_the_reason_is_still_plain(self):
        self.make_reporter(doctor=False).report_new()
        self.assertEqual(self.alerts_sent, [])
        self.fail(error="HTTPConnectionPool: Max retries exceeded, token=abc123def456ghi")
        self.router.failures.report_new()
        text = self.alerts_sent[0][1]
        self.assertIn("не получилось подключиться", text)
        self.assertNotIn("abc123def456ghi", text)
        self.assertIn("service rejected", plain_reason("401 Unauthorized", "en"))
        self.assertIn("ошибка «boom»", plain_reason("boom", "ru"))

    def test_muted_waits_and_does_not_ask_the_model(self):
        self.fail()
        self.alerts.mute(60)
        self.assertEqual(self.reporter.report_new(), 0)
        self.assertEqual(self.model.calls, [])
        self.alerts.unmute()
        self.assertEqual(self.reporter.report_new(), 1)

    def test_many_old_failures_become_one_summary(self):
        for number in range(5):
            self.fail(f"задача {number}")
        self.assertEqual(self.reporter.report_new(), 5)
        self.assertEqual(self.reporter.report_new(), 0)
        self.assertEqual(len(self.alerts_sent), 1)
        self.assertIn("Не выполнились задачи: 5.", self.alerts_sent[0][1])
        self.assertIn("job:dropall", self.pressable(self.alerts_sent[0][2]["buttons"]))
        reply = self.callback("job:dropall")
        self.assertIn("5", reply.text)
        self.assertEqual(self.jobs.count(status="failed"), 0)

    def test_a_read_only_request_is_repeated_with_reading_tools(self):
        self.model.answer.update(transient=True, read_only=True)
        job_id = self.fail()
        self.reporter.report_new()
        text = self.alerts_sent[0][1]
        self.assertIn("только читая", text)
        self.assertIn("Диск занят на 40%.", text)
        self.assertEqual(self.status(job_id), "dismissed")
        tools = self.brain.looks[0][2]["tools"]
        self.assertFalse(tools & {"run_on_server", "add_event", "station_command", "say"})

    def test_nothing_is_repeated_on_its_own_when_it_may_change_things(self):
        self.model.answer.update(transient=True, read_only=False)
        self.fail("перезапусти сервис")
        self.fail("обнови сайт", kind="agent")
        self.reporter.report_new()
        self.assertEqual(self.brain.looks, [])
        self.model.answer.update(read_only=True)
        self.brain.look_answer = NEEDS_ACTION
        third = self.fail("включи свет")
        self.reporter.report_new()
        self.assertEqual(self.status(third), "failed")
        self.assertIn("Не выполнилась задача", self.alerts_sent[-1][1])

    def test_a_task_that_just_failed_is_told_once(self):
        job_id = self.fail(kind="agent")
        self.alerts.mute(60)  # the user asked for this one, so they still hear
        self.assertTrue(self.reporter.report_task("tg:100", job_id))
        self.alerts.unmute()
        self.assertEqual(self.reporter.report_new(), 0)
        self.assertEqual(len(self.alerts_sent), 1)
        self.assertFalse(self.reporter.report_task("yandex-user", job_id))

        said = []
        runner = TaskRunner(None, self.settings, jobs=self.jobs, notify=lambda *a: said.append(a))
        runner.on_failure = self.reporter.report_task
        number = int(self.jobs.start("tg:100", "задача", kind="agent"))
        runner._finish(Task(number, "tg:100", "telegram", "задача"), "ошибка", "boom")
        self.assertEqual(said, [])
        self.assertEqual(len(self.alerts_sent), 2)
        number = int(self.jobs.start("tg:100", "голосом", kind="agent"))
        runner._finish(Task(number, "tg:100", "yandex", "голосом"), "ошибка", "boom")
        self.assertEqual(len(said), 1)


class ButtonTests(FailureFixture):
    def test_details_and_dismiss(self):
        job_id = self.fail(user="yandex-user")  # said to the speaker
        details = self.callback(f"job:show:{job_id}")
        self.assertIn("read timed out", details.text)
        reply = self.callback(f"job:drop:{job_id}")
        self.assertIn("убрана", reply.text)
        self.assertEqual(reply.edit_message_id, 20)
        self.assertEqual(self.status(job_id), "dismissed")
        self.assertEqual(self.callback(f"job:drop:{job_id}").toast, "Этой задачи уже нет в списке.")

    def test_retry_runs_it_like_a_new_message(self):
        job_id = self.fail()
        self.callback(f"job:retry:{job_id}")
        self.assertEqual(self.conversation.requests[-1].utterance, "проверь диск")
        self.assertEqual(self.status(job_id), "dismissed")
        self.callback(f"job:retry:{job_id}")
        self.assertEqual(len(self.conversation.requests), 1)

    def test_fix_runs_once_and_only_what_was_shown(self):
        job_id = self.fail()
        self.reporter.report_new()
        self.callback(f"job:fix:{job_id}")
        self.assertEqual(
            self.conversation.requests[-1].utterance, "Проверь OpenCode и перезапусти его"
        )
        self.callback(f"job:fix:{job_id}")
        self.assertEqual(len(self.conversation.requests), 1)

    def test_a_stranger_can_do_nothing(self):
        job_id = self.fail()
        self.reporter.report_new()
        for data in ("retry", "fix", "drop", "show"):
            self.callback(f"job:{data}:{job_id}", chat_id="300", user_id="300")
        self.callback("job:dropall", chat_id="300", user_id="300")
        self.assertEqual(self.conversation.requests, [])
        self.assertEqual(self.status(job_id), "failed")

    def test_work_screen_lists_failures_until_they_are_dismissed(self):
        job_id = self.fail(user="yandex-user")
        screen = self.cmd("/jobs")
        self.assertIn("Не выполнились", screen.text)
        buttons = [b[1] for row in screen.buttons for b in row]
        self.assertIn(f"job:retry:{job_id}", buttons)
        after = self.callback(f"job:drop:{job_id}:w")
        self.assertNotIn("Не выполнились", after.text)


class ServerProblemTests(FailureFixture):
    def test_a_problem_is_investigated_and_told_once(self):
        self.alerts.investigate = self.reporter.investigate
        for count in (60, 75, 90):
            self.clock[0] += 3600
            self.alerts.evaluate_runtime(outbox_stats={"pending": count})
        self.assertEqual(len(self.alerts_sent), 1)
        _chat, text, kwargs = self.alerts_sent[0]
        self.assertIn("Очередь доставки выросла: 60", text)
        self.assertIn("Почему: OpenCode не ответил вовремя.", text)
        fix = self.pressable(kwargs["buttons"])[0]
        self.assertTrue(fix.startswith("job:fix:r"))
        self.callback(fix)
        self.assertEqual(len(self.conversation.requests), 1)

        self.alerts.evaluate_runtime(outbox_stats={"pending": 0})
        self.assertIn("Проблема устранена", self.alerts_sent[-1][1])

    def test_the_old_counter_alert_goes_away_quietly(self):
        self.telegram_store.set_alert(
            "runtime:jobs:failed", active=True, message="Есть упавшие фоновые задачи: 1."
        )
        self.alerts.evaluate_runtime()
        self.assertEqual(self.alerts_sent, [])
        self.assertEqual(self.alerts.status()["active_count"], 0)


class DiagnosisTests(unittest.TestCase):
    def test_only_a_usable_answer_counts(self):
        self.assertIsNone(parse_diagnosis("не знаю"))
        self.assertIsNone(parse_diagnosis('{"fix": "x"}'))
        found = parse_diagnosis('Вот: {"cause": "нет места", "transient": "yes"}')
        self.assertEqual((found.cause, found.task, found.transient), ("нет места", "", False))

    def test_no_model_no_diagnosis(self):
        doctor = Doctor(None, brain=SimpleNamespace(available=False), model_client=None)
        self.assertIsNone(doctor.diagnose("x", "ru"))
