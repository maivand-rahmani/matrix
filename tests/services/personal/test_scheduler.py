import os
import tempfile
import threading
import time
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from matrix_alice.config import Settings
from matrix_alice.integrations.storage.personal_store import PersonalStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.personal.scheduler import SchedulerService

TZ = "Europe/Moscow"
USER = "u1"
NOW = datetime(2026, 12, 29, 10, 0, tzinfo=ZoneInfo(TZ)).timestamp()


def ts(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(TZ)).timestamp()


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.db = SqliteDatabase(
            os.path.join(self.tmpdir.name, "scheduler.sqlite3")
        )
        self.addCleanup(self.db.close)
        self.store = PersonalStore(self.db)
        self.settings = Settings(user_timezone=TZ)
        self.executed = []
        self.svc = SchedulerService(
            self.store, self.settings, self._executor, now_fn=lambda: NOW
        )

    def _executor(self, reminder):
        self.executed.append(reminder)
        if reminder.get("text") == "boom":
            raise RuntimeError("executor failure")

    def test_once_reminder_fires_and_disables(self):
        self.store.add_reminder(USER, "позвонить маме", "once", NOW + 60)
        self.assertEqual(self.svc.tick(NOW + 30), [])
        self.assertEqual(self.executed, [])

        processed = self.svc.tick(NOW + 60)
        self.assertEqual(len(processed), 1)
        self.assertEqual(
            [reminder["text"] for reminder in self.executed], ["позвонить маме"]
        )
        self.assertEqual(self.store.due_reminders(NOW + 60), [])

        reminder = self.store.list_reminders(USER, include_disabled=True)[0]
        self.assertFalse(reminder["enabled"])
        self.assertAlmostEqual(reminder["last_run_at"], NOW + 60)
        self.assertAlmostEqual(reminder["next_run_at"], NOW + 60)

        self.assertEqual(self.svc.tick(NOW + 120), [])
        self.assertEqual(len(self.executed), 1)

    def test_daily_reminder_reschedules_and_runs_next_day(self):
        run_at = ts(2026, 12, 30, 8, 0)
        self.store.add_reminder(
            USER,
            "утренняя сводка",
            "daily",
            run_at,
            time_of_day="08:00",
            action_kind="digest",
        )
        processed = self.svc.tick(run_at)
        self.assertEqual(len(processed), 1)

        reminder = self.store.list_reminders(USER)[0]
        self.assertTrue(reminder["enabled"])
        self.assertAlmostEqual(reminder["next_run_at"], ts(2026, 12, 31, 8, 0))
        self.assertAlmostEqual(reminder["last_run_at"], run_at)

        self.assertEqual(self.svc.tick(run_at + 60), [])

        self.assertEqual(len(self.svc.tick(ts(2026, 12, 31, 8, 0))), 1)
        self.assertEqual(len(self.executed), 2)
        reminder = self.store.list_reminders(USER)[0]
        self.assertAlmostEqual(reminder["next_run_at"], ts(2027, 1, 1, 8, 0))

    def test_weekly_reminder_advances_seven_days(self):
        run_at = ts(2027, 1, 1, 18, 0)  # Friday
        self.store.add_reminder(
            USER,
            "проверить сервер",
            "weekly",
            run_at,
            time_of_day="18:00",
            weekdays=(4,),
            action_kind="agent",
        )
        self.svc.tick(run_at)
        reminder = self.store.list_reminders(USER)[0]
        self.assertTrue(reminder["enabled"])
        self.assertAlmostEqual(reminder["next_run_at"], ts(2027, 1, 8, 18, 0))

    def test_weekdays_reminder_skips_weekend(self):
        run_at = ts(2027, 1, 1, 9, 0)  # Friday
        self.store.add_reminder(
            USER,
            "зарядка",
            "weekdays",
            run_at,
            time_of_day="09:00",
            weekdays=(0, 1, 2, 3, 4),
        )
        self.svc.tick(run_at)
        reminder = self.store.list_reminders(USER)[0]
        self.assertTrue(reminder["enabled"])
        self.assertAlmostEqual(reminder["next_run_at"], ts(2027, 1, 4, 9, 0))

    def test_executor_exception_does_not_stop_processing(self):
        self.store.add_reminder(USER, "boom", "once", NOW + 10)
        self.store.add_reminder(USER, "после", "once", NOW + 10)

        processed = self.svc.tick(NOW + 10)
        self.assertEqual(len(processed), 2)
        self.assertEqual(
            [reminder["text"] for reminder in self.executed], ["boom", "после"]
        )
        self.assertEqual(self.store.list_reminders(USER), [])
        all_reminders = self.store.list_reminders(USER, include_disabled=True)
        self.assertTrue(all(not r["enabled"] for r in all_reminders))

    def test_start_respects_enabled_flag(self):
        disabled = self.settings.with_overrides(scheduler_enabled=False)
        svc = SchedulerService(
            self.store, disabled, self._executor, now_fn=lambda: NOW
        )
        self.assertFalse(svc.start())
        self.assertFalse(svc.running)

    def test_start_and_stop_with_fast_poll(self):
        fast = self.settings.with_overrides(scheduler_poll=0.02)
        fired = threading.Event()

        def executor(reminder):
            self.executed.append(reminder)
            fired.set()

        svc = SchedulerService(
            self.store, fast, executor, now_fn=lambda: NOW + 60
        )
        self.store.add_reminder(USER, "фоновое", "once", NOW + 10)
        self.assertTrue(svc.start())
        self.assertTrue(fired.wait(2.0))
        self.assertTrue(svc.running)
        svc.stop(timeout=2.0)
        self.assertFalse(svc.running)
        self.assertEqual(len(self.executed), 1)

    def test_agent_busy_and_failed_retries_with_backoff(self):
        run_at = NOW + 10
        self.store.add_reminder(
            USER, "проверь сервер", "once", run_at, action_kind="agent"
        )
        reminder_id = self.store.list_reminders(USER)[0]["id"]
        calls = []

        def executor(reminder):
            calls.append(dict(reminder))
            if len(calls) == 1:
                return {"status": "busy", "error": "занят"}
            if len(calls) == 2:
                raise RuntimeError("agent failed")
            return None

        settings = self.settings.with_overrides(
            scheduler_retry_attempts=3,
            scheduler_retry_backoff_seconds=10.0,
        )
        svc = SchedulerService(
            self.store, settings, executor, now_fn=lambda: NOW
        )

        self.assertEqual(len(svc.tick(run_at)), 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["attempt"], 1)
        self.assertEqual(calls[0]["retry_attempt"], 1)
        self.assertEqual(calls[0]["timezone"], TZ)
        state = svc.retry_state(reminder_id)
        self.assertEqual(state["failures"], 1)
        self.assertEqual(state["last_error"], "занят")
        self.assertEqual(state["next_retry_at"], run_at + 10.0)
        self.assertFalse(state["exhausted"])
        reminder = self.store.list_reminders(USER)[0]
        self.assertTrue(reminder["enabled"])
        self.assertAlmostEqual(reminder["next_run_at"], run_at + 10.0)
        self.assertAlmostEqual(reminder["last_run_at"], run_at)

        # Not due during backoff.
        self.assertEqual(svc.tick(run_at + 5.0), [])
        self.assertEqual(len(calls), 1)

        # Second failure doubles the backoff.
        self.assertEqual(len(svc.tick(run_at + 10.0)), 1)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["attempt"], 2)
        self.assertEqual(calls[1]["retry_failures"], 1)
        state = svc.retry_state(reminder_id)
        self.assertEqual(state["failures"], 2)
        self.assertEqual(state["last_error"], "agent failed")
        self.assertEqual(state["next_retry_at"], run_at + 30.0)
        reminder = self.store.list_reminders(USER)[0]
        self.assertAlmostEqual(reminder["next_run_at"], run_at + 30.0)

        self.assertEqual(svc.tick(run_at + 29.0), [])
        self.assertEqual(len(svc.tick(run_at + 30.0)), 1)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[2]["attempt"], 3)
        self.assertEqual(calls[2]["retry_failures"], 2)
        self.assertIsNone(svc.retry_state(reminder_id))
        reminder = self.store.list_reminders(USER, include_disabled=True)[0]
        self.assertFalse(reminder["enabled"])
        self.assertAlmostEqual(reminder["last_run_at"], run_at + 30.0)

    def test_agent_retry_exhaustion_disables_once_reminder(self):
        run_at = NOW + 10
        self.store.add_reminder(
            USER, "всегда занят", "once", run_at, action_kind="agent"
        )
        reminder_id = self.store.list_reminders(USER)[0]["id"]
        calls = []

        def executor(reminder):
            calls.append(reminder)
            return "busy"

        settings = self.settings.with_overrides(
            scheduler_retry_attempts=2,
            scheduler_retry_backoff_seconds=5.0,
        )
        svc = SchedulerService(
            self.store, settings, executor, now_fn=lambda: NOW
        )
        self.assertEqual(len(svc.tick(run_at)), 1)
        self.assertEqual(len(svc.tick(run_at + 5.0)), 1)
        self.assertEqual(len(calls), 2)
        state = svc.retry_state(reminder_id)
        self.assertTrue(state["exhausted"])
        self.assertEqual(state["failures"], 2)
        self.assertIsNone(state["next_retry_at"])
        reminder = self.store.list_reminders(USER, include_disabled=True)[0]
        self.assertFalse(reminder["enabled"])
        self.assertEqual(svc.tick(run_at + 100.0), [])
        self.assertEqual(len(calls), 2)

    def test_timezone_resolver_and_preferences_hook(self):
        run_at = ts(2026, 12, 30, 8, 0)
        self.store.add_reminder(
            "u_tz",
            "проверь сервер",
            "daily",
            run_at,
            time_of_day="08:00",
            action_kind="agent",
        )
        executed = []

        def executor(reminder):
            executed.append(dict(reminder))

        resolver = lambda user_id: (  # noqa: E731
            "Asia/Vladivostok" if user_id == "u_tz" else ""
        )
        svc = SchedulerService(
            self.store,
            self.settings,
            executor,
            now_fn=lambda: NOW,
            timezone_resolver=resolver,
        )
        self.assertEqual(svc.resolve_timezone("u_tz"), "Asia/Vladivostok")
        self.assertEqual(svc.resolve_timezone("other"), TZ)
        self.assertEqual(len(svc.tick(run_at)), 1)
        self.assertEqual(len(executed), 1)
        self.assertEqual(executed[0]["timezone"], "Asia/Vladivostok")
        self.assertEqual(executed[0]["tz_name"], "Asia/Vladivostok")
        self.assertEqual(executed[0]["user_timezone"], "Asia/Vladivostok")
        reminder = self.store.list_reminders("u_tz")[0]
        # run_at is 08:00 Moscow = 15:00 Vladivostok; next 08:00 local is
        # 01:00 Moscow the next day.
        self.assertAlmostEqual(
            reminder["next_run_at"], ts(2026, 12, 31, 1, 0)
        )

        class Prefs:
            def get(self, user_id):
                if user_id == "u2":
                    return {"timezone": "Asia/Yekaterinburg"}
                return None

        def bad_resolver(user_id):
            if user_id == "bad":
                raise RuntimeError("resolver down")
            return None

        svc2 = SchedulerService(
            self.store,
            self.settings,
            executor,
            now_fn=lambda: NOW,
            timezone_resolver=bad_resolver,
            preferences=Prefs(),
        )
        self.assertEqual(
            svc2.resolve_timezone("u2"), "Asia/Yekaterinburg"
        )
        self.assertEqual(svc2.resolve_timezone("bad"), TZ)
        self.assertEqual(svc2.resolve_timezone("unknown"), TZ)

    def test_async_dispatch_uses_bounded_executor(self):
        run_at = NOW + 10
        for index in range(5):
            self.store.add_reminder(USER, f"r{index}", "once", run_at)

        cond = threading.Condition()
        release = threading.Event()
        started = []
        active = 0
        max_active = 0

        def executor(reminder):
            nonlocal active, max_active
            with cond:
                active += 1
                max_active = max(max_active, active)
                started.append(reminder["text"])
                cond.notify_all()
            release.wait(2.0)
            with cond:
                active -= 1
                cond.notify_all()

        svc = SchedulerService(
            self.store,
            self.settings,
            executor,
            now_fn=lambda: NOW + 10,
            max_workers=2,
            async_dispatch=True,
        )
        try:
            first = svc.tick(run_at)
            self.assertEqual(len(first), 2)
            with cond:
                self.assertTrue(
                    cond.wait_for(lambda: active == 2, timeout=2.0)
                )
            self.assertEqual(svc.bounded_executor.max_workers, 2)
            self.assertEqual(svc.bounded_executor.pending, 2)

            # Pool is full: repeated ticks must not grow the queue/threads.
            second = svc.tick(run_at)
            self.assertEqual(second, [])
            self.assertEqual(svc.bounded_executor.pending, 2)

            release.set()
            self.assertTrue(
                _wait_for(
                    lambda: svc.bounded_executor.pending == 0, timeout=2.0
                )
            )
            third = svc.tick(run_at)
            self.assertEqual(len(third), 2)
            self.assertTrue(
                _wait_for(
                    lambda: svc.bounded_executor.pending == 0, timeout=2.0
                )
            )
            fourth = svc.tick(run_at)
            self.assertEqual(len(fourth), 1)
            self.assertTrue(
                _wait_for(
                    lambda: svc.bounded_executor.pending == 0, timeout=2.0
                )
            )
            self.assertEqual(len(started), 5)
            self.assertEqual(max_active, 2)
            self.assertEqual(self.store.list_reminders(USER), [])
        finally:
            release.set()
            svc.stop(timeout=0.5)


def _wait_for(predicate, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return bool(predicate())


if __name__ == "__main__":
    unittest.main()
