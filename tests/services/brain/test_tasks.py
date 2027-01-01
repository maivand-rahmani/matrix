"""Task runner primitives for owner-scoped Mini App runs."""

import threading
import unittest
from unittest import mock

from matrix_alice.config import Settings
from matrix_alice.core.agent.model_policy import AgentModel
from matrix_alice.integrations.storage import JobStore, SqliteDatabase
from matrix_alice.services.brain.tasks import (
    CANCEL_INTERRUPT_FAILED,
    CANCEL_REQUESTED,
    CANCEL_UNAVAILABLE,
    CancelRequestResult,
    Task,
    TaskRunner,
    TaskStartError,
)
from matrix_alice.services.jobs import JobService


FINAL_MESSAGES = [
    {
        "type": "assistant",
        "content": [{"type": "text", "text": "Итог: готово"}],
    }
]


class State:
    def __init__(self):
        self.values = {}
        self.writes = []

    def get_state(self, key, default=None):
        return self.values.get(key, default)

    def set_state(self, key, value):
        self.values[key] = str(value)
        self.writes.append((key, str(value)))


class FakeJobs:
    def __init__(self, result="7", error=None):
        self.result = result
        self.error = error
        self.starts = []
        self.finishes = []
        self.status_marks = []

    def start(self, user_id, command, **kwargs):
        self.starts.append((user_id, command, kwargs))
        if self.error is not None:
            raise self.error
        return self.result

    def finish(self, number, status, result="", error=""):
        self.finishes.append((number, status, result, error))

    def mark_status(self, number, status, **kwargs):
        self.status_marks.append((number, status))
        return True


class FailingStore:
    def create(self, *args, **kwargs):
        raise RuntimeError("disk full")


class RecordingOpenCode:
    def __init__(self, messages=None, interrupt_error=None):
        self.messages = FINAL_MESSAGES if messages is None else messages
        self.interrupt_error = interrupt_error
        self.create_calls = []
        self.prompts = []
        self.interrupts = []

    def create_session(self, title, directory, **options):
        self.create_calls.append(
            {"title": title, "directory": directory, "options": dict(options)}
        )
        return "ses_raw_secret"

    def prompt(self, session_id, text):
        self.prompts.append((session_id, text))

    def wait(self, session_id):
        pass

    def list_messages(self, session_id, limit=30):
        return self.messages

    def interrupt(self, session_id):
        self.interrupts.append(session_id)
        if self.interrupt_error is not None:
            raise self.interrupt_error


class BlockingInterruptOpenCode(RecordingOpenCode):
    def __init__(self, fail_first=False):
        super().__init__()
        self.fail_first = fail_first
        self.started = threading.Event()
        self.release = threading.Event()
        self._interrupt_lock = threading.Lock()

    def interrupt(self, session_id):
        with self._interrupt_lock:
            index = len(self.interrupts)
            self.interrupts.append(session_id)
        if index == 0:
            self.started.set()
            self.release.wait(2)
            if self.fail_first:
                raise RuntimeError("first interrupt failed")


class BlockingWorkspace:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()

    def read(self, name):
        self.started.set()
        self.release.wait(2)
        return "проект matrix"


class ControlledSubmissionOpenCode(RecordingOpenCode):
    def __init__(self, interrupt_errors=(), prompt_error=None):
        super().__init__()
        self.prompt_started = threading.Event()
        self.prompt_release = threading.Event()
        self.interrupt_errors = list(interrupt_errors)
        self.prompt_error = prompt_error
        self.prompt_attempts = 0
        self._interrupt_lock = threading.Lock()

    def prompt(self, session_id, text):
        self.prompt_attempts += 1
        self.prompt_started.set()
        self.prompt_release.wait(2)
        if self.prompt_error is not None:
            raise self.prompt_error
        super().prompt(session_id, text)

    def interrupt(self, session_id):
        with self._interrupt_lock:
            self.interrupts.append(session_id)
            error = (
                self.interrupt_errors.pop(0)
                if self.interrupt_errors
                else None
            )
        if error is not None:
            raise error


class WaitFailingOpenCode(RecordingOpenCode):
    def __init__(self):
        super().__init__()
        self.list_messages_calls = 0

    def wait(self, session_id):
        raise RuntimeError("private wait detail")

    def list_messages(self, session_id, limit=30):
        self.list_messages_calls += 1
        return super().list_messages(session_id, limit=limit)


class BlockingWaitFailingOpenCode(RecordingOpenCode):
    def __init__(self):
        super().__init__()
        self.wait_started = threading.Event()
        self.wait_release = threading.Event()
        self.list_messages_calls = 0

    def wait(self, session_id):
        self.wait_started.set()
        self.wait_release.wait(2)
        raise TimeoutError("private wait timeout")

    def list_messages(self, session_id, limit=30):
        self.list_messages_calls += 1
        return super().list_messages(session_id, limit=limit)


class TimeoutAfterSubmitOpenCode(RecordingOpenCode):
    def prompt(self, session_id, text):
        self.prompts.append((session_id, text))
        raise TimeoutError("private timeout detail")


class LegacyOpenCode:
    """A fake with the old create_session signature, without strict_options."""

    def __init__(self):
        self.create_calls = []
        self.prompts = []

    def create_session(self, title, directory, model=None, agent=None):
        self.create_calls.append((title, directory, model, agent))
        return "ses_1"

    def prompt(self, session_id, text):
        self.prompts.append((session_id, text))

    def wait(self, session_id):
        pass

    def list_messages(self, session_id, limit=30):
        return FINAL_MESSAGES

    def interrupt(self, session_id):
        pass


class Workspace:
    def read(self, name):
        return "проект matrix"


class StartRequirementTests(unittest.TestCase):
    def test_require_job_without_jobs_fails_before_thread(self):
        state = State()
        runner = TaskRunner(RecordingOpenCode(), Settings(), state=state)
        with mock.patch(
            "matrix_alice.services.brain.tasks.threading.Thread"
        ) as thread:
            with self.assertRaises(TaskStartError):
                runner.start("tg:1", "miniapp", "проверь", require_job=True)
            thread.assert_not_called()
        self.assertEqual(runner._tasks, {})
        self.assertEqual(state.writes, [])

    def test_require_job_rejects_bad_job_ids_before_thread(self):
        for bad in ("", "0", 0, -1, "abc", None, True, False, 7.0):
            with self.subTest(bad=bad):
                jobs = FakeJobs(result=bad)
                runner = TaskRunner(
                    RecordingOpenCode(), Settings(), jobs=jobs
                )
                with mock.patch(
                    "matrix_alice.services.brain.tasks.threading.Thread"
                ) as thread:
                    with self.assertRaises(TaskStartError):
                        runner.start(
                            "tg:1", "miniapp", "проверь", require_job=True
                        )
                    thread.assert_not_called()
                self.assertEqual(runner._tasks, {})

    def test_require_job_wraps_job_store_failure_before_thread(self):
        jobs = FakeJobs(error=RuntimeError("db locked"))
        runner = TaskRunner(RecordingOpenCode(), Settings(), jobs=jobs)
        with mock.patch(
            "matrix_alice.services.brain.tasks.threading.Thread"
        ) as thread:
            with self.assertRaises(TaskStartError) as caught:
                runner.start("tg:1", "miniapp", "проверь", require_job=True)
            thread.assert_not_called()
        self.assertIsInstance(caught.exception.__cause__, RuntimeError)
        self.assertEqual(runner._tasks, {})

    def test_require_job_persistence_failure_with_job_service(self):
        jobs = JobService(Settings(), FailingStore())
        runner = TaskRunner(RecordingOpenCode(), Settings(), jobs=jobs)
        with mock.patch(
            "matrix_alice.services.brain.tasks.threading.Thread"
        ) as thread:
            with self.assertRaises(TaskStartError):
                runner.start("tg:1", "miniapp", "проверь", require_job=True)
            thread.assert_not_called()
        self.assertEqual(runner._tasks, {})

    def test_require_job_uses_positive_job_id(self):
        for good in ("42", 7):
            with self.subTest(good=good):
                jobs = FakeJobs(result=good)
                runner = TaskRunner(
                    RecordingOpenCode(), Settings(), jobs=jobs
                )
                with mock.patch(
                    "matrix_alice.services.brain.tasks.threading.Thread"
                ) as thread:
                    number = runner.start(
                        "tg:1", "miniapp", "проверь", require_job=True
                    )
                    thread.assert_called_once()
                self.assertEqual(number, int(good))
                self.assertEqual(runner._tasks[number].number, int(good))
                self.assertEqual(
                    jobs.starts,
                    [
                        (
                            "tg:1",
                            "проверь",
                            {"background": True, "kind": "agent"},
                        )
                    ],
                )

    def test_require_job_collision_with_live_task_fails_without_replacing(self):
        state = State()
        jobs = FakeJobs(result="")
        runner = TaskRunner(
            RecordingOpenCode(),
            Settings(),
            jobs=jobs,
            state=state,
            poll_seconds=0.01,
        )
        with mock.patch(
            "matrix_alice.services.brain.tasks.threading.Thread"
        ) as first_thread:
            first_number = runner.start("tg:1", "miniapp", "старая задача")
            first_thread.assert_called_once()
        self.assertEqual(first_number, 1)
        original = runner._tasks[1]
        original_writes = list(state.writes)
        jobs.result = "1"

        with mock.patch(
            "matrix_alice.services.brain.tasks.threading.Thread"
        ) as collision_thread:
            with self.assertRaises(TaskStartError):
                runner.start(
                    "tg:2", "miniapp", "новая задача", require_job=True
                )
            collision_thread.assert_not_called()

        self.assertEqual(list(runner._tasks), [1])
        self.assertIs(runner._tasks[1], original)
        self.assertEqual(original.user_id, "tg:1")
        self.assertEqual(original.text, "старая задача")
        self.assertEqual(original.status, "выполняется")
        self.assertFalse(original.cancelled.is_set())
        self.assertEqual(state.writes, original_writes)
        self.assertEqual(len(jobs.starts), 2)
        self.assertEqual(
            jobs.finishes,
            [("1", "failed", "", "task number collision")],
        )

    def test_degraded_start_without_require_job_is_unchanged(self):
        jobs = FakeJobs(result="")  # a job store that could not persist
        runner = TaskRunner(
            RecordingOpenCode(),
            Settings(),
            jobs=jobs,
            poll_seconds=0.01,
        )
        with mock.patch(
            "matrix_alice.services.brain.tasks.threading.Thread"
        ) as thread:
            number = runner.start("tg:1", "telegram", "проверь")
            thread.assert_called_once()
            call_kwargs = thread.call_args.kwargs
            self.assertEqual(call_kwargs["kwargs"], {})
        self.assertEqual(number, 1)
        call_kwargs["target"](
            *call_kwargs["args"], **call_kwargs["kwargs"]
        )
        self.assertEqual(runner._tasks[1].status, "готова")


class StrictOptionsTests(unittest.TestCase):
    def start_and_get_worker(self, runner, *args, **kwargs):
        with mock.patch(
            "matrix_alice.services.brain.tasks.threading.Thread"
        ) as thread:
            number = runner.start(*args, **kwargs)
            return number, thread.call_args.kwargs

    def test_start_passes_strict_options_to_run_only_when_enabled(self):
        opencode = RecordingOpenCode()
        settings = Settings(
            agent_model_provider="should-not-be-used",
            opencode_agent="should-not-be-used",
        )
        runner = TaskRunner(
            opencode,
            settings,
            workspace=Workspace(),
            poll_seconds=0.01,
        )
        chosen = AgentModel("opencode-go", "chosen", "max")
        # AgentModel snapshots pass through unchanged as well.
        number, worker = self.start_and_get_worker(
            runner,
            "tg:1",
            "miniapp",
            "проверь диск",
            model=chosen,
            agent="build",
            strict_options=True,
        )
        self.assertEqual(worker["kwargs"], {"strict_options": True})
        self.assertEqual(worker["target"].__func__, runner.run.__func__)
        self.assertIs(worker["target"].__self__, runner)
        worker["target"](*worker["args"], **worker["kwargs"])
        call = opencode.create_calls[0]
        self.assertEqual(call["title"], f"alice:task-{number}")
        self.assertEqual(call["directory"], settings.opencode_dir)
        self.assertEqual(call["options"]["model"], chosen)
        self.assertEqual(call["options"]["agent"], "build")
        self.assertIs(call["options"]["strict_options"], True)
        prompt = opencode.prompts[0][1]
        self.assertIn("проект matrix", prompt)
        self.assertIn("проверь диск", prompt)
        self.assertEqual(runner._tasks[number].status, "готова")

    def test_explicit_directory_is_used_persisted_and_resumed(self):
        opencode = RecordingOpenCode()
        settings = Settings(opencode_dir="/srv/default")
        state = State()
        runner = TaskRunner(opencode, settings, state=state, poll_seconds=0.01)
        number, worker = self.start_and_get_worker(
            runner,
            "tg:1",
            "miniapp",
            "в отдельной папке",
            strict_options=True,
            directory="/srv/frozen-directory",
        )
        stored = state.values["tasks:running"]
        self.assertIn("/srv/frozen-directory", stored)
        self.assertIn('"directory": "/srv/frozen-directory"', stored)
        worker["target"](*worker["args"], **worker["kwargs"])
        self.assertEqual(
            opencode.create_calls[0]["directory"], "/srv/frozen-directory"
        )

        state.values["tasks:running"] = stored
        resumed = TaskRunner(
            RecordingOpenCode(), Settings(opencode_dir="/srv/new-default"),
            state=state, poll_seconds=0.01,
        )
        with mock.patch(
            "matrix_alice.services.brain.tasks.threading.Thread"
        ):
            self.assertEqual(resumed.resume(), 1)
        self.assertEqual(
            resumed._tasks[number].directory, "/srv/frozen-directory"
        )

    def test_strict_options_snapshot_survives_default_changes(self):
        opencode = RecordingOpenCode()
        settings = Settings(
            agent_model_provider="provider",
            agent_model_standard="before",
            opencode_agent="agent-before",
        )
        runner = TaskRunner(opencode, settings, poll_seconds=0.01)
        runner.default_model = lambda: "provider/default-before"
        chosen = "provider/chosen-snapshot/low"
        number, worker = self.start_and_get_worker(
            runner,
            "tg:1",
            "miniapp",
            "проверь диск",
            model=chosen,
            agent="snapshot-agent",
            strict_options=True,
        )
        runner.settings = Settings(
            agent_model_provider="provider",
            agent_model_standard="after",
            opencode_agent="agent-after",
        )
        runner.default_model = lambda: "provider/default-after"
        worker["target"](*worker["args"], **worker["kwargs"])
        self.assertEqual(runner._tasks[number].status, "готова")
        self.assertEqual(
            opencode.create_calls[0]["options"],
            {
                "model": chosen,
                "agent": "snapshot-agent",
                "strict_options": True,
            },
        )

    def test_empty_strict_options_mean_opencode_default(self):
        opencode = RecordingOpenCode()
        settings = Settings(
            agent_model_provider="provider",
            agent_model_standard="before",
            opencode_agent="agent-before",
        )
        runner = TaskRunner(opencode, settings, poll_seconds=0.01)

        def forbidden_default():
            raise AssertionError("strict mode must not read default_model")

        runner.default_model = forbidden_default
        number, worker = self.start_and_get_worker(
            runner,
            "tg:1",
            "miniapp",
            "проверь диск",
            model=None,
            agent="",
            strict_options=True,
        )
        runner.settings = Settings(
            agent_model_provider="provider",
            agent_model_standard="after",
            opencode_agent="agent-after",
        )
        worker["target"](*worker["args"], **worker["kwargs"])
        self.assertEqual(runner._tasks[number].status, "готова")
        options = opencode.create_calls[0]["options"]
        self.assertNotIn("model", options)
        self.assertNotIn("agent", options)
        self.assertEqual(options, {"strict_options": True})

    def test_default_start_and_legacy_fake_get_no_strict_options(self):
        opencode = LegacyOpenCode()
        runner = TaskRunner(opencode, Settings(), poll_seconds=0.01)
        with mock.patch(
            "matrix_alice.services.brain.tasks.threading.Thread"
        ) as thread:
            number = runner.start("tg:1", "telegram", "проверь")
            call_kwargs = thread.call_args.kwargs
            self.assertEqual(call_kwargs["kwargs"], {})
        call_kwargs["target"](*call_kwargs["args"], **call_kwargs["kwargs"])
        self.assertEqual(runner._tasks[number].status, "готова")
        self.assertEqual(len(opencode.create_calls), 1)


class LiveStatusAndCancelTests(unittest.TestCase):
    def make_runner(self, interrupt_error=None, session_id="ses_raw_secret"):
        opencode = RecordingOpenCode(interrupt_error=interrupt_error)
        jobs = FakeJobs()
        runner = TaskRunner(opencode, Settings(), jobs=jobs)
        record = Task(
            7,
            "tg:1",
            "miniapp",
            "проверь диск",
            session_id=session_id,
        )
        runner._tasks[7] = record
        return runner, opencode, record, jobs

    def test_live_status_is_owner_scoped_and_hides_session_id(self):
        runner, _opencode, record, _jobs = self.make_runner()
        status = runner.live_status("tg:1", 7)
        self.assertIsNotNone(status)
        self.assertEqual(status["number"], 7)
        self.assertEqual(status["status"], "выполняется")
        self.assertTrue(status["running"])
        self.assertEqual(status["text"], "проверь диск")
        self.assertEqual(status["channel"], "miniapp")
        self.assertFalse(status["cancel_requested"])
        self.assertTrue(status["can_cancel"])
        self.assertNotIn("session_id", status)
        self.assertNotIn("ses_raw_secret", repr(status))

        self.assertIsNone(runner.live_status("tg:2", 7))
        self.assertIsNone(runner.live_status("tg:1", 99))
        self.assertIsNone(runner.live_status("tg:1", "bad"))
        self.assertIsNone(runner.live_status("tg:1", True))
        record.status = "готова"
        self.assertIsNone(runner.live_status("tg:1", 7))

    def test_request_cancel_without_session_requests_safely(self):
        runner, opencode, record, jobs = self.make_runner(session_id="")
        result = runner.request_cancel("tg:1", 7)
        self.assertIsInstance(result, CancelRequestResult)
        self.assertEqual(result.outcome, CANCEL_REQUESTED)
        self.assertTrue(result.requested)
        self.assertFalse(result.retryable)
        self.assertEqual(result["outcome"], CANCEL_REQUESTED)
        self.assertTrue(record.cancelled.is_set())
        self.assertEqual(record.status, "выполняется")
        self.assertEqual(opencode.interrupts, [])
        self.assertEqual(jobs.finishes, [])
        self.assertTrue(runner.live_status("tg:1", 7)["cancel_requested"])
        repeat = runner.request_cancel("tg:1", 7)
        self.assertEqual(repeat.outcome, CANCEL_REQUESTED)
        self.assertTrue(record.cancelled.is_set())
        self.assertEqual(opencode.interrupts, [])

    def test_request_cancel_sends_interrupt_then_sets_event(self):
        runner, opencode, record, jobs = self.make_runner()
        result = runner.request_cancel("tg:1", 7)
        self.assertEqual(result.outcome, CANCEL_REQUESTED)
        self.assertEqual(opencode.interrupts, ["ses_raw_secret"])
        self.assertTrue(record.cancelled.is_set())
        self.assertEqual(record.status, "выполняется")
        self.assertEqual(jobs.finishes, [])
        self.assertNotIn("ses_raw_secret", repr(result))

    def test_request_cancel_is_idempotent_after_accepted_request(self):
        runner, opencode, record, jobs = self.make_runner()
        first = runner.request_cancel("tg:1", 7)
        self.assertEqual(first.outcome, CANCEL_REQUESTED)
        self.assertEqual(opencode.interrupts, ["ses_raw_secret"])
        self.assertTrue(record.cancelled.is_set())

        opencode.interrupt_error = RuntimeError("must not interrupt again")
        second = runner.request_cancel("tg:1", 7)
        self.assertEqual(second.outcome, CANCEL_REQUESTED)
        self.assertTrue(second.requested)
        self.assertFalse(second.retryable)
        self.assertEqual(second.number, 7)
        self.assertEqual(opencode.interrupts, ["ses_raw_secret"])
        self.assertTrue(record.cancelled.is_set())
        self.assertEqual(record.status, "выполняется")
        self.assertEqual(jobs.finishes, [])

    def test_concurrent_request_cancel_interrupts_once(self):
        opencode = BlockingInterruptOpenCode()
        runner = TaskRunner(opencode, Settings(), jobs=FakeJobs())
        record = Task(
            7, "tg:1", "miniapp", "проверь диск", session_id="ses_raw_secret"
        )
        runner._tasks[7] = record
        results = []

        def call():
            results.append(runner.request_cancel("tg:1", 7))

        first = threading.Thread(target=call)
        first.start()
        self.assertTrue(opencode.started.wait(2))
        second = threading.Thread(target=call)
        second.start()
        second.join(0.05)
        self.assertTrue(second.is_alive())
        self.assertEqual(opencode.interrupts, ["ses_raw_secret"])
        self.assertEqual(results, [])

        opencode.release.set()
        first.join(2)
        second.join(2)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(opencode.interrupts, ["ses_raw_secret"])
        self.assertEqual(
            [result.outcome for result in results],
            [CANCEL_REQUESTED, CANCEL_REQUESTED],
        )
        self.assertTrue(record.cancelled.is_set())

    def test_concurrent_request_cancel_does_not_fake_success_after_failure(self):
        opencode = BlockingInterruptOpenCode(fail_first=True)
        runner = TaskRunner(opencode, Settings(), jobs=FakeJobs())
        record = Task(
            7, "tg:1", "miniapp", "проверь диск", session_id="ses_raw_secret"
        )
        runner._tasks[7] = record
        results = []

        def call():
            results.append(runner.request_cancel("tg:1", 7))

        first = threading.Thread(target=call)
        first.start()
        self.assertTrue(opencode.started.wait(2))
        second = threading.Thread(target=call)
        second.start()
        second.join(0.05)
        self.assertTrue(second.is_alive())
        self.assertEqual(results, [])
        self.assertFalse(record.cancelled.is_set())

        opencode.release.set()
        first.join(2)
        second.join(2)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(len(opencode.interrupts), 2)
        self.assertEqual(
            sorted(result.outcome for result in results),
            sorted([CANCEL_INTERRUPT_FAILED, CANCEL_REQUESTED]),
        )
        failed = [
            result
            for result in results
            if result.outcome == CANCEL_INTERRUPT_FAILED
        ][0]
        self.assertTrue(failed.retryable)
        self.assertTrue(record.cancelled.is_set())

    def test_interrupt_failure_is_retryable_and_does_not_cancel(self):
        error = RuntimeError("upstream refused ses_raw_secret")
        runner, opencode, record, jobs = self.make_runner(
            interrupt_error=error
        )
        result = runner.request_cancel("tg:1", 7)
        self.assertEqual(result.outcome, CANCEL_INTERRUPT_FAILED)
        self.assertFalse(result.requested)
        self.assertTrue(result.retryable)
        self.assertEqual(result["outcome"], CANCEL_INTERRUPT_FAILED)
        self.assertFalse(record.cancelled.is_set())
        self.assertEqual(record.status, "выполняется")
        self.assertEqual(len(opencode.interrupts), 1)
        self.assertEqual(jobs.finishes, [])
        self.assertTrue(runner.live_status("tg:1", 7)["can_cancel"])
        self.assertNotIn("ses_raw_secret", repr(result))

        opencode.interrupt_error = None
        retry = runner.request_cancel("tg:1", 7)
        self.assertEqual(retry.outcome, CANCEL_REQUESTED)
        self.assertTrue(record.cancelled.is_set())
        self.assertEqual(len(opencode.interrupts), 2)

    def test_request_cancel_fails_closed_for_other_owners_unknown_and_done(self):
        runner, opencode, record, _jobs = self.make_runner()
        for user_id, number in (
            ("tg:2", 7),
            ("tg:1", 99),
            ("tg:1", "bad"),
            ("tg:1", True),
            ("tg:1", 0),
        ):
            with self.subTest(user_id=user_id, number=number):
                result = runner.request_cancel(user_id, number)
                self.assertEqual(result.outcome, CANCEL_UNAVAILABLE)
                self.assertFalse(result.requested)
                self.assertIsNone(result.number)
                self.assertEqual(result["outcome"], CANCEL_UNAVAILABLE)
        self.assertEqual(opencode.interrupts, [])
        self.assertFalse(record.cancelled.is_set())

        done = Task(
            8,
            "tg:1",
            "miniapp",
            "готово",
            status="готова",
            session_id="ses_raw_secret",
        )
        runner._tasks[8] = done
        result = runner.request_cancel("tg:1", 8)
        self.assertEqual(result.outcome, CANCEL_UNAVAILABLE)
        self.assertEqual(opencode.interrupts, [])
        self.assertFalse(done.cancelled.is_set())
        self.assertEqual(done.status, "готова")

    def test_legacy_cancel_api_is_preserved(self):
        runner, opencode, record, _jobs = self.make_runner()
        self.assertEqual(
            runner.cancel("tg:2", 7), "Такая задача сейчас не идёт."
        )
        self.assertFalse(record.cancelled.is_set())
        self.assertEqual(
            runner.cancel("tg:1", 7), "Останавливаю задачу №7."
        )
        self.assertTrue(record.cancelled.is_set())
        self.assertEqual(opencode.interrupts, ["ses_raw_secret"])
        record.status = "готова"
        self.assertEqual(
            runner.cancel("tg:1", 7), "Такая задача сейчас не идёт."
        )


class SubmissionRaceTests(unittest.TestCase):
    def start_worker(self, runner, record):
        worker = threading.Thread(
            target=runner.run,
            args=(record, "normal", None),
            kwargs={"strict_options": True},
            daemon=True,
        )
        worker.start()
        return worker

    def test_cancelled_strict_task_skips_session_and_submission(self):
        opencode = RecordingOpenCode()
        jobs = FakeJobs()
        runner = TaskRunner(opencode, Settings(), jobs=jobs)
        record = Task(1, "tg:1", "miniapp", "проверь диск")
        runner._tasks[1] = record

        result = runner.request_cancel("tg:1", 1)
        self.assertEqual(result.outcome, CANCEL_REQUESTED)

        worker = self.start_worker(runner, record)
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(opencode.create_calls, [])
        self.assertEqual(opencode.prompts, [])
        self.assertEqual(opencode.interrupts, [])
        self.assertEqual(record.status, "отменена")
        self.assertEqual(jobs.finishes, [("1", "cancelled", "", "отменена")])
        self.assertEqual(jobs.status_marks, [])

    def test_cancel_before_prompt_skips_remote_submission(self):
        workspace = BlockingWorkspace()
        opencode = RecordingOpenCode()
        jobs = FakeJobs()
        runner = TaskRunner(
            opencode,
            Settings(),
            jobs=jobs,
            workspace=workspace,
            poll_seconds=0.01,
        )
        record = Task(1, "tg:1", "miniapp", "проверь диск")
        runner._tasks[1] = record
        worker = self.start_worker(runner, record)
        self.assertTrue(workspace.started.wait(2))
        self.assertEqual(record.session_id, "ses_raw_secret")

        result = runner.request_cancel("tg:1", 1)
        self.assertEqual(result.outcome, CANCEL_REQUESTED)
        self.assertEqual(opencode.interrupts, ["ses_raw_secret"])
        self.assertTrue(record.cancelled.is_set())
        self.assertFalse(record.submission_intent)

        workspace.release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(opencode.create_calls), 1)
        self.assertEqual(opencode.prompts, [])
        self.assertEqual(record.status, "отменена")
        self.assertEqual(jobs.finishes, [("1", "cancelled", "", "отменена")])
        self.assertEqual(jobs.status_marks, [])

    def test_cancel_during_prompt_returns_and_keeps_single_submission(self):
        opencode = ControlledSubmissionOpenCode()
        jobs = FakeJobs()
        runner = TaskRunner(
            opencode, Settings(), jobs=jobs, poll_seconds=0.01
        )
        record = Task(1, "tg:1", "miniapp", "проверь диск")
        runner._tasks[1] = record
        worker = self.start_worker(runner, record)
        self.assertTrue(opencode.prompt_started.wait(2))

        result = runner.request_cancel("tg:1", 1)
        self.assertEqual(result.outcome, CANCEL_REQUESTED)
        self.assertEqual(opencode.interrupts, ["ses_raw_secret"])
        self.assertTrue(record.cancelled.is_set())
        self.assertTrue(worker.is_alive())

        opencode.prompt_release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(opencode.create_calls), 1)
        self.assertEqual(opencode.prompt_attempts, 1)
        self.assertEqual(len(opencode.prompts), 1)
        self.assertEqual(
            opencode.interrupts, ["ses_raw_secret", "ses_raw_secret"]
        )
        self.assertEqual(record.status, "cancel_requested")
        self.assertNotEqual(record.status, "отменена")
        self.assertEqual(jobs.finishes, [])
        self.assertEqual(jobs.status_marks, [("1", "cancel_requested")])

    def test_failed_interrupt_is_retryable_without_duplicate_prompt(self):
        opencode = ControlledSubmissionOpenCode(
            interrupt_errors=[RuntimeError("private first failure")]
        )
        jobs = FakeJobs()
        runner = TaskRunner(
            opencode, Settings(), jobs=jobs, poll_seconds=0.01
        )
        record = Task(1, "tg:1", "miniapp", "проверь диск")
        runner._tasks[1] = record
        worker = self.start_worker(runner, record)
        self.assertTrue(opencode.prompt_started.wait(2))

        first = runner.request_cancel("tg:1", 1)
        self.assertEqual(first.outcome, CANCEL_INTERRUPT_FAILED)
        self.assertTrue(first.retryable)
        self.assertFalse(record.cancelled.is_set())
        second = runner.request_cancel("tg:1", 1)
        self.assertEqual(second.outcome, CANCEL_REQUESTED)
        self.assertTrue(record.cancelled.is_set())
        self.assertEqual(
            opencode.interrupts, ["ses_raw_secret", "ses_raw_secret"]
        )

        opencode.prompt_release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(opencode.prompt_attempts, 1)
        self.assertEqual(len(opencode.prompts), 1)
        self.assertEqual(
            opencode.interrupts,
            ["ses_raw_secret", "ses_raw_secret", "ses_raw_secret"],
        )
        self.assertEqual(record.status, "cancel_requested")
        self.assertEqual(jobs.finishes, [])
        self.assertEqual(jobs.status_marks, [("1", "cancel_requested")])

    def test_failed_interrupt_before_submission_retries_once(self):
        workspace = BlockingWorkspace()
        opencode = ControlledSubmissionOpenCode(
            interrupt_errors=[RuntimeError("private first failure")]
        )
        jobs = FakeJobs()
        runner = TaskRunner(
            opencode,
            Settings(),
            jobs=jobs,
            workspace=workspace,
            poll_seconds=0.01,
        )
        record = Task(1, "tg:1", "miniapp", "проверь диск")
        runner._tasks[1] = record
        worker = self.start_worker(runner, record)
        self.assertTrue(workspace.started.wait(2))

        first = runner.request_cancel("tg:1", 1)
        self.assertEqual(first.outcome, CANCEL_INTERRUPT_FAILED)
        self.assertFalse(record.cancelled.is_set())
        workspace.release.set()
        self.assertTrue(opencode.prompt_started.wait(2))
        self.assertEqual(opencode.prompts, [])

        second = runner.request_cancel("tg:1", 1)
        self.assertEqual(second.outcome, CANCEL_REQUESTED)
        self.assertTrue(record.cancelled.is_set())
        opencode.prompt_release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(opencode.prompt_attempts, 1)
        self.assertEqual(len(opencode.prompts), 1)
        self.assertEqual(
            opencode.interrupts,
            ["ses_raw_secret", "ses_raw_secret", "ses_raw_secret"],
        )
        self.assertEqual(record.status, "cancel_requested")
        self.assertEqual(jobs.finishes, [])
        self.assertEqual(jobs.status_marks, [("1", "cancel_requested")])

    def test_cancel_after_intent_before_prompt_body_no_false_cancel(self):
        opencode = RecordingOpenCode()
        original_prompt = opencode.prompt
        prompt_entered = threading.Event()
        prompt_release = threading.Event()

        def gated_prompt(session_id, text):
            prompt_entered.set()
            prompt_release.wait(2)
            original_prompt(session_id, text)

        opencode.prompt = gated_prompt
        jobs = FakeJobs()
        runner = TaskRunner(
            opencode, Settings(), jobs=jobs, poll_seconds=0.01
        )
        record = Task(1, "tg:1", "miniapp", "проверь диск")
        runner._tasks[1] = record
        worker = self.start_worker(runner, record)
        self.assertTrue(prompt_entered.wait(2))
        self.assertTrue(record.submission_intent)
        self.assertEqual(opencode.prompts, [])

        first = runner.request_cancel("tg:1", 1)
        self.assertEqual(first.outcome, CANCEL_REQUESTED)
        self.assertEqual(opencode.interrupts, ["ses_raw_secret"])
        repeat = runner.request_cancel("tg:1", 1)
        self.assertEqual(repeat.outcome, CANCEL_REQUESTED)
        self.assertEqual(opencode.interrupts, ["ses_raw_secret"])
        self.assertTrue(record.cancelled.is_set())
        self.assertTrue(worker.is_alive())

        prompt_release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(opencode.prompts), 1)
        self.assertEqual(
            opencode.interrupts, ["ses_raw_secret", "ses_raw_secret"]
        )
        self.assertEqual(record.status, "cancel_requested")
        self.assertNotEqual(record.status, "отменена")
        self.assertEqual(jobs.finishes, [])
        self.assertEqual(jobs.status_marks, [("1", "cancel_requested")])

        after = runner.request_cancel("tg:1", 1)
        self.assertEqual(after.outcome, CANCEL_REQUESTED)
        self.assertEqual(
            opencode.interrupts, ["ses_raw_secret", "ses_raw_secret"]
        )

    def test_prompt_timeout_without_cancel_stays_unknown(self):
        opencode = TimeoutAfterSubmitOpenCode()
        jobs = FakeJobs()
        runner = TaskRunner(
            opencode, Settings(), jobs=jobs, poll_seconds=0.01
        )
        record = Task(1, "tg:1", "miniapp", "проверь диск")
        with mock.patch(
            "matrix_alice.services.brain.tasks.log"
        ) as log:
            runner.run(record, "normal", None, strict_options=True)
        log.assert_called_once_with("agent task failed", 1, "TimeoutError")
        self.assertEqual(len(opencode.prompts), 1)
        self.assertEqual(record.status, "unknown")
        self.assertEqual(jobs.finishes, [])
        self.assertEqual(jobs.status_marks, [("1", "unknown")])

    def test_prompt_timeout_after_cancel_stays_cancel_requested(self):
        opencode = ControlledSubmissionOpenCode(
            prompt_error=TimeoutError("private timeout detail")
        )
        jobs = FakeJobs()
        runner = TaskRunner(
            opencode, Settings(), jobs=jobs, poll_seconds=0.01
        )
        record = Task(1, "tg:1", "miniapp", "проверь диск")
        runner._tasks[1] = record
        worker = self.start_worker(runner, record)
        self.assertTrue(opencode.prompt_started.wait(2))

        result = runner.request_cancel("tg:1", 1)
        self.assertEqual(result.outcome, CANCEL_REQUESTED)
        self.assertEqual(opencode.interrupts, ["ses_raw_secret"])
        with mock.patch(
            "matrix_alice.services.brain.tasks.log"
        ) as log:
            opencode.prompt_release.set()
            worker.join(2)
        log.assert_called_once_with("agent task failed", 1, "TimeoutError")
        self.assertFalse(worker.is_alive())
        self.assertEqual(opencode.prompt_attempts, 1)
        self.assertEqual(
            opencode.interrupts, ["ses_raw_secret", "ses_raw_secret"]
        )
        self.assertEqual(record.status, "cancel_requested")
        self.assertEqual(jobs.finishes, [])
        self.assertEqual(jobs.status_marks, [("1", "cancel_requested")])

    def test_non_strict_cancellation_keeps_legacy_cancelled_finish(self):
        opencode = ControlledSubmissionOpenCode()
        jobs = FakeJobs()
        runner = TaskRunner(
            opencode, Settings(), jobs=jobs, poll_seconds=0.01
        )
        record = Task(1, "tg:1", "telegram", "проверь диск")
        runner._tasks[1] = record
        worker = threading.Thread(
            target=runner.run,
            args=(record, "normal", None),
            daemon=True,
        )
        worker.start()
        self.assertTrue(opencode.prompt_started.wait(2))

        result = runner.request_cancel("tg:1", 1)
        self.assertEqual(result.outcome, CANCEL_REQUESTED)
        opencode.prompt_release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(opencode.prompts), 1)
        self.assertEqual(opencode.interrupts, ["ses_raw_secret"])
        self.assertEqual(record.status, "отменена")
        self.assertEqual(jobs.finishes, [("1", "cancelled", "", "отменена")])
        self.assertEqual(jobs.status_marks, [])


class WaitFailureTests(unittest.TestCase):
    def test_strict_wait_failure_does_not_finish_from_partial_messages(self):
        opencode = WaitFailingOpenCode()
        jobs = FakeJobs()
        runner = TaskRunner(
            opencode, Settings(), jobs=jobs, poll_seconds=0.01
        )
        record = Task(1, "tg:1", "miniapp", "проверь диск")
        with mock.patch(
            "matrix_alice.services.brain.tasks.log"
        ) as log:
            runner.run(record, "normal", None, strict_options=True)
        log.assert_called_once_with("task wait failed", 1, "RuntimeError")
        self.assertEqual(len(opencode.prompts), 1)
        self.assertEqual(opencode.list_messages_calls, 0)
        self.assertEqual(record.status, "unknown")
        self.assertEqual(jobs.finishes, [])
        self.assertEqual(jobs.status_marks, [("1", "unknown")])

    def test_strict_wait_failure_with_concurrent_cancel_stays_requested(self):
        opencode = BlockingWaitFailingOpenCode()
        jobs = FakeJobs()
        runner = TaskRunner(
            opencode, Settings(), jobs=jobs, poll_seconds=0.01
        )
        record = Task(1, "tg:1", "miniapp", "проверь диск")
        runner._tasks[1] = record
        worker = threading.Thread(
            target=runner.run,
            args=(record, "normal", None),
            kwargs={"strict_options": True},
            daemon=True,
        )
        worker.start()
        self.assertTrue(opencode.wait_started.wait(2))
        self.assertEqual(len(opencode.prompts), 1)

        result = runner.request_cancel("tg:1", 1)
        self.assertEqual(result.outcome, CANCEL_REQUESTED)
        self.assertEqual(opencode.interrupts, ["ses_raw_secret"])
        opencode.wait_release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(opencode.list_messages_calls, 0)
        self.assertEqual(record.status, "cancel_requested")
        self.assertNotEqual(record.status, "готова")
        self.assertEqual(jobs.finishes, [])
        self.assertEqual(jobs.status_marks, [("1", "cancel_requested")])


class UnresolvedJobPersistenceTests(unittest.TestCase):
    def make_jobs(self):
        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        store = JobStore(db)
        return JobService(Settings(), store), store

    def capture_worker(self, runner, *args, **kwargs):
        with mock.patch(
            "matrix_alice.services.brain.tasks.threading.Thread"
        ) as thread:
            number = runner.start(*args, **kwargs)
            call = thread.call_args
        return number, call

    def test_prompt_timeout_persists_nonterminal_unknown_job(self):
        jobs, store = self.make_jobs()
        runner = TaskRunner(
            TimeoutAfterSubmitOpenCode(),
            Settings(),
            jobs=jobs,
            poll_seconds=0.01,
        )
        number, call = self.capture_worker(
            runner,
            "tg:1",
            "miniapp",
            "проверь диск",
            require_job=True,
            strict_options=True,
        )
        worker_args = call.kwargs
        worker_args["target"](
            *worker_args["args"], **worker_args["kwargs"]
        )
        job = store.get(number)
        self.assertEqual(job["status"], "unknown")
        self.assertIsNone(job["finished_at"])
        self.assertEqual(jobs.get(number)["status"], "unknown")

    def test_wait_failure_with_partial_answer_persists_unknown_not_done(self):
        jobs, store = self.make_jobs()
        opencode = WaitFailingOpenCode()
        runner = TaskRunner(
            opencode, Settings(), jobs=jobs, poll_seconds=0.01
        )
        number, call = self.capture_worker(
            runner,
            "tg:1",
            "miniapp",
            "проверь диск",
            require_job=True,
            strict_options=True,
        )
        worker_args = call.kwargs
        worker_args["target"](
            *worker_args["args"], **worker_args["kwargs"]
        )
        job = store.get(number)
        self.assertEqual(job["status"], "unknown")
        self.assertIsNone(job["finished_at"])
        self.assertEqual(jobs.get(number)["status"], "unknown")
        self.assertEqual(opencode.list_messages_calls, 0)
        self.assertEqual(runner._tasks[number].status, "unknown")

    def test_ambiguous_cancel_persists_nonterminal_cancel_requested_job(self):
        jobs, store = self.make_jobs()
        opencode = ControlledSubmissionOpenCode()
        runner = TaskRunner(
            opencode, Settings(), jobs=jobs, poll_seconds=0.01
        )
        number, call = self.capture_worker(
            runner,
            "tg:1",
            "miniapp",
            "проверь диск",
            require_job=True,
            strict_options=True,
        )
        worker_args = call.kwargs
        worker = threading.Thread(
            target=worker_args["target"],
            args=worker_args["args"],
            kwargs=worker_args["kwargs"],
            daemon=True,
        )
        worker.start()
        self.assertTrue(opencode.prompt_started.wait(2))
        result = runner.request_cancel("tg:1", number)
        self.assertEqual(result.outcome, CANCEL_REQUESTED)
        opencode.prompt_release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        job = store.get(number)
        self.assertEqual(job["status"], "cancel_requested")
        self.assertIsNone(job["finished_at"])
        self.assertEqual(jobs.get(number)["status"], "cancel_requested")


class FailureLogPrivacyTests(unittest.TestCase):
    def test_run_miniapp_failure_logs_exception_type_only(self):
        opencode = RecordingOpenCode()

        def fail_create(*args, **kwargs):
            raise RuntimeError("private task text ses_raw_secret")

        opencode.create_session = fail_create
        runner = TaskRunner(opencode, Settings())
        record = Task(1, "tg:1", "miniapp", "секретная задача")
        with mock.patch(
            "matrix_alice.services.brain.tasks.log"
        ) as log:
            runner.run(record, "normal", None, strict_options=True)
        log.assert_called_once_with("agent task failed", 1, "RuntimeError")
        self.assertEqual(record.status, "ошибка")

    def test_follow_wait_miniapp_failure_logs_exception_type_only(self):
        opencode = WaitFailingOpenCode()
        runner = TaskRunner(opencode, Settings(), poll_seconds=0.01)
        record = Task(2, "tg:1", "miniapp", "секретная задача")
        runner._tasks[2] = record
        with mock.patch(
            "matrix_alice.services.brain.tasks.log"
        ) as log:
            runner._follow(record, None)
        log.assert_called_once_with("task wait failed", 2, "RuntimeError")
        self.assertEqual(record.status, "готова")
        self.assertEqual(opencode.list_messages_calls, 1)

    def test_resume_miniapp_failure_logs_exception_type_only(self):
        opencode = RecordingOpenCode()

        def fail_list(session_id, limit=30):
            raise RuntimeError("private resume detail")

        opencode.list_messages = fail_list
        runner = TaskRunner(opencode, Settings(), poll_seconds=0.01)
        record = Task(
            3,
            "tg:1",
            "miniapp",
            "секретная задача",
            session_id="ses_raw_secret",
        )
        with mock.patch(
            "matrix_alice.services.brain.tasks.log"
        ) as log:
            runner._resume_one(record)
        log.assert_called_once_with(
            "agent task resume failed", 3, "RuntimeError"
        )
        self.assertEqual(record.status, "ошибка")

    def test_progress_miniapp_failure_logs_exception_type_only(self):
        opencode = RecordingOpenCode()

        def fail_list(session_id, limit=50):
            raise RuntimeError("private progress detail")

        opencode.list_messages = fail_list
        runner = TaskRunner(opencode, Settings())
        record = Task(
            4,
            "tg:1",
            "miniapp",
            "секретная задача",
            session_id="ses_raw_secret",
        )
        with mock.patch(
            "matrix_alice.services.brain.tasks.log"
        ) as log:
            runner._relay(record, lambda line: None, [])
        log.assert_called_once_with(
            "task progress failed", 4, "RuntimeError"
        )

    def test_other_channel_failure_logs_keep_repr(self):
        opencode = RecordingOpenCode()
        error = RuntimeError("private chat detail")

        def fail_create(*args, **kwargs):
            raise error

        opencode.create_session = fail_create
        runner = TaskRunner(opencode, Settings())
        record = Task(5, "tg:1", "telegram", "задача")
        with mock.patch(
            "matrix_alice.services.brain.tasks.log"
        ) as log:
            runner.run(record, "normal", None)
        log.assert_called_once_with(
            "agent task failed", 5, repr(error)
        )


class CompletedBackgroundStatusTests(unittest.TestCase):
    def test_completed_background_task_status_shows_final_result_not_in_background(self):
        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        store = JobStore(db)
        jobs = JobService(Settings(), store)
        runner = TaskRunner(
            RecordingOpenCode(), Settings(), jobs=jobs, poll_seconds=0.01
        )
        with mock.patch(
            "matrix_alice.services.brain.tasks.threading.Thread"
        ) as thread:
            number = runner.start("tg:1", "telegram", "проверь диск")
            worker = thread.call_args.kwargs
        worker["target"](*worker["args"], **worker["kwargs"])

        job = store.get(number)
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["result"], "Итог: готово")

        # A fresh runner has no in-memory tasks and must read the job store,
        # where the finished background job must show its final status.
        restarted = TaskRunner(
            RecordingOpenCode(), Settings(), jobs=jobs, poll_seconds=0.01
        )
        text = restarted.status("tg:1")
        self.assertIn("проверь диск — готово", text)
        self.assertNotIn("в фоне", text)


class NotificationTests(unittest.TestCase):
    def make_runner(self):
        sent = []
        finished = []
        jobs = FakeJobs()
        runner = TaskRunner(
            RecordingOpenCode(),
            Settings(),
            jobs=jobs,
            notify=lambda user, channel, text: sent.append(
                (user, channel, text)
            ),
        )
        runner.on_finished = lambda record, status: finished.append(
            (record.number, status)
        )
        return runner, sent, finished, jobs

    def test_miniapp_completion_does_not_notify_telegram_chat(self):
        runner, sent, finished, jobs = self.make_runner()
        record = Task(3, "tg:1", "miniapp", "проверь диск")
        runner._finish(record, "готова", "полный результат")
        self.assertEqual(sent, [])
        self.assertEqual(record.result, "полный результат")
        self.assertEqual(finished, [(3, "готова")])
        self.assertEqual(
            jobs.finishes,
            [("3", "done", "полный результат", "")],
        )

        failed = Task(4, "tg:1", "miniapp", "проверь диск")
        runner._finish(failed, "ошибка", "boom")
        self.assertEqual(sent, [])
        self.assertEqual(
            jobs.finishes[-1], ("4", "failed", "", "boom")
        )

    def test_goal_and_chat_notifications_are_preserved(self):
        runner, sent, finished, _jobs = self.make_runner()
        goal = Task(5, "tg:1", "goal", "цель")
        runner._finish(goal, "готова", "итог")
        self.assertEqual(sent, [])
        chat = Task(6, "tg:1", "telegram", "проверь диск")
        runner._finish(chat, "готова", "итог")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "tg:1")
        self.assertEqual(sent[0][1], "telegram")
        self.assertIn("итог", sent[0][2])
        self.assertEqual(finished, [(5, "готова"), (6, "готова")])


if __name__ == "__main__":
    unittest.main()
