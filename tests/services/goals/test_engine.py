"""Goals from creation to completion, across events and restarts."""

import json
import tempfile
import unittest
from pathlib import Path

from matrix_alice.core.autonomy import decide
from matrix_alice.integrations.storage import EventStore, GoalStore, SqliteDatabase
from matrix_alice.services.events import EventBus
from matrix_alice.services.goals import (
    EventTriage,
    Executors,
    GoalEngine,
    GoalError,
    GoalService,
    Planner,
)
from matrix_alice.services.runtime import Notifier, Runtime

USER = "tg:1"


def plan(*steps, criteria=("готово",)):
    return json.dumps({"criteria": list(criteria), "summary": "план", "steps": list(steps)})


def review(done=False, **extra):
    return json.dumps({"criteria_met": [done], "done": done, "summary": "итог", **extra})


class FakeModel:
    available = True

    def __init__(self):
        self.answers = []
        self.prompts = []

    def chat(self, messages, **_options):
        self.prompts.append("\n".join(m["content"] for m in messages))
        return self.answers.pop(0) if self.answers else ""


class Config:
    autonomy = "assist"
    limits = {"parallel_steps": 2, "steps_day": 50}

    def limit(self, name):
        return self.limits[name]

    def get(self, name, default=None):
        return default


class Tasks:
    def __init__(self):
        self.started = []
        self.cancelled = []

    def cancel(self, user_id, number):
        self.cancelled.append(number)

    def start(self, user_id, channel, text, **_options):
        self.started.append(text)
        return len(self.started)


class Inline(Executors):
    """Run think and research steps at once instead of in a thread."""

    def _thread(self, step_id, work):
        self.done(step_id, *work())


class Clock:
    now = 1_800_000_000.0

    def __call__(self):
        return self.now


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "m.db")
        self.clock = Clock()
        self.config = Config()
        self.model = FakeModel()
        self.tasks = Tasks()
        self.sent = []
        self.start()

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def start(self):
        """Build everything on the same database, as after a restart."""
        self.db = SqliteDatabase(self.path)
        self.goals = GoalService(GoalStore(self.db), clock=self.clock)
        self.bus = EventBus(EventStore(self.db), clock=self.clock)
        self.notifier = Notifier(self.send)
        self.engine = GoalEngine(
            self.goals,
            Planner(self.model),
            Inline(model=self.model, tasks=self.tasks, config=self.config),
            self.config,
            notify=self.notifier.notify,
            clock=self.clock,
        )
        self.bus.subscribe("waiting", ("*",), self.engine.on_event)
        self.bus.subscribe("tasks", ("task.finished",), self.engine.on_task)
        self.runtime = Runtime(self.bus, self.engine, self.notifier, clock=self.clock)

    def restart(self):
        self.db.close()
        self.start()

    def send(self, user_id, text, buttons=None):
        self.sent.append((user_id, text, buttons))
        return True

    def tick(self, later=0.0):
        self.clock.now += later
        self.runtime.tick()

    def steps(self, goal_id):
        return {s.number: s for s in self.goals.steps(goal_id)}

    def finish_task(self, number, ok=True, result="сделано"):
        self.bus.publish(
            "task.finished",
            f"Задача №{number}",
            {"channel": "goal", "number": number, "ok": ok, "result": result, "expected": True},
            key=f"task:{number}",
            user_id=USER,
        )


class LifecycleTest(Base):
    def test_goal_is_planned_worked_on_and_completed(self):
        goal = self.goals.create(USER, "Написать обзор")
        self.model.answers = [
            plan(
                {"n": 1, "title": "Продумать", "do": "составь план", "kind": "think"},
                {"n": 2, "title": "Черновик", "do": "напиши", "kind": "think", "after": [1]},
            ),
            "структура",
            "текст",
            review(done=True),
        ]
        for _ in range(4):
            self.tick(1)
            if self.goals.get(goal.id).status == "completed":
                break
        self.assertEqual(self.goals.get(goal.id).status, "completed")
        self.assertEqual([s.status for s in self.steps(goal.id).values()], ["done", "done"])
        self.assertIn("структура", self.model.prompts[2])  # the second step saw the first
        self.assertIn("Цель достигнута", self.sent[-1][1])

    def test_a_goal_is_not_complete_while_a_criterion_is_not_met(self):
        goal = self.goals.create(USER, "Цель", criteria=["А", "Б"])
        self.model.answers = [
            plan({"n": 1, "title": "Шаг", "do": "x", "kind": "think"}),
            "ответ",
            json.dumps({"done": True, "criteria_met": [True, False], "summary": "почти"}),
        ]
        self.tick()
        self.tick(1)
        self.assertEqual(self.goals.get(goal.id).status, "active")

    def test_server_work_waits_for_the_users_yes_and_runs_once(self):
        goal = self.goals.create(USER, "Обновить проект")
        self.model.answers = [plan({"n": 1, "title": "Обновить", "do": "обнови зависимости", "kind": "server"})]
        self.tick()
        step = self.steps(goal.id)[1]
        self.assertEqual(step.status, "approval")
        self.assertEqual(self.tasks.started, [])
        self.assertIn(f"gl:ok:{step.id}", str(self.sent[-1][2]))
        with self.assertRaises(GoalError):
            self.goals.approve(step.id, True, "tg:2")  # somebody else
        self.goals.approve(step.id, True, USER)
        self.tick(1)
        self.tick(1)
        self.assertEqual(len(self.tasks.started), 1)
        with self.assertRaises(GoalError):
            self.goals.approve(step.id, True, USER)

        self.model.answers = [review(done=True)]
        self.finish_task(1)
        self.tick(1)
        self.assertEqual(self.goals.get(goal.id).status, "completed")

    def test_full_autonomy_still_asks_before_something_destructive(self):
        self.config.autonomy = "act"
        goal = self.goals.create(USER, "Порядок на сервере")
        self.model.answers = [
            plan(
                {"n": 1, "title": "Проверить", "do": "посмотри место на диске", "kind": "server"},
                {"n": 2, "title": "Очистить", "do": "удали старые тома", "kind": "server"},
            )
        ]
        self.tick()
        self.assertEqual(self.steps(goal.id)[1].status, "running")
        self.assertEqual(self.steps(goal.id)[2].status, "approval")

    def test_an_answer_and_an_event_wake_the_goal(self):
        goal = self.goals.create(USER, "Релиз")
        self.model.answers = [
            plan(
                {"n": 1, "title": "Какая версия?", "do": "Какую версию выпускать?", "kind": "ask"},
                {"n": 2, "title": "Ждать", "do": "дождаться релиза", "kind": "wait",
                 "wait_for": "github.release", "after": [1]},
                {"n": 3, "title": "Объявить", "do": "составь объявление", "kind": "think", "after": [2]},
            )
        ]
        self.tick()
        step = self.goals.questions(USER)[0][1]
        self.goals.answer(step.id, "2.0", USER)
        self.tick(1)
        self.assertEqual(self.steps(goal.id)[2].status, "waiting")
        self.model.answers = ["объявление"]
        self.bus.publish("github.release", "repo: релиз v2.0", untrusted=True, key="r1")
        self.tick(1)
        self.tick(1)
        self.assertEqual(self.steps(goal.id)[3].result, "объявление")

    def test_pause_direction_and_off_switch(self):
        goal = self.goals.create(USER, "Цель")
        self.goals.set_status(goal.id, "pause", USER)
        self.tick()
        self.assertEqual(self.model.prompts, [])
        self.goals.set_status(goal.id, "resume", USER)
        self.config.autonomy = "off"
        self.tick(1)
        self.assertEqual(self.model.prompts, [])
        self.config.autonomy = "observe"
        self.model.answers = [plan({"n": 1, "title": "Старый", "do": "x", "kind": "research"})]
        self.tick(100_000)
        self.assertEqual(self.steps(goal.id)[1].status, "approval")
        self.goals.update(goal.id, USER, direction="сначала другое")
        self.assertEqual(self.steps(goal.id)[1].status, "skipped")


class StopTest(Base):
    def test_switching_off_or_cancelling_stops_running_work(self):
        self.config.autonomy = "act"
        goal = self.goals.create(USER, "Долгая")
        self.model.answers = [plan({"n": 1, "title": "Собрать", "do": "собери проект", "kind": "server"})]
        self.tick()
        self.assertEqual(self.engine.halt(), 0)
        self.goals.set_status(goal.id, "cancel", USER)
        self.assertEqual(self.engine.halt(), 1)
        self.assertEqual(self.tasks.cancelled, [1])
        self.assertEqual(self.steps(goal.id)[1].status, "failed")
        self.finish_task(1, ok=False, result="")  # the late answer changes nothing
        self.tick(1)
        self.assertEqual(self.bus.store.recent(1)[0]["status"], "done")
        self.assertEqual(self.steps(goal.id)[1].result, "остановлено вами")


class RestartTest(Base):
    def test_thinking_is_repeated_but_server_work_is_not(self):
        self.config.autonomy = "act"
        goal = self.goals.create(USER, "Долгая цель")
        self.model.answers = [plan({"n": 1, "title": "Собрать", "do": "собери проект", "kind": "server"})]
        self.tick()
        self.assertEqual(len(self.tasks.started), 1)

        self.restart()
        self.assertEqual(self.engine.recover(running_tasks=()), 1)
        self.tick(1)
        self.assertEqual(self.steps(goal.id)[1].status, "approval")
        self.assertEqual(len(self.tasks.started), 1)
        self.assertIn("прервался", self.sent[-1][1])

    def test_a_task_that_survived_the_restart_still_delivers(self):
        self.config.autonomy = "act"
        goal = self.goals.create(USER, "Долгая цель")
        self.model.answers = [plan({"n": 1, "title": "Собрать", "do": "собери проект", "kind": "server"})]
        self.tick()
        self.restart()
        self.assertEqual(self.engine.recover(running_tasks=[1]), 0)
        self.model.answers = [review(done=True)]
        self.finish_task(1)
        self.tick(1)
        self.assertEqual(self.steps(goal.id)[1].status, "done")
        self.assertEqual(self.goals.get(goal.id).status, "completed")


class EventBusTest(Base):
    def test_each_event_is_stored_once_and_failures_are_retried_per_handler(self):
        seen, failures = [], [True]

        def flaky(event):
            if failures:
                failures.pop()
                raise RuntimeError("down")
            seen.append(event.type)

        good = []
        self.bus.subscribe("good", ("ext",), lambda e: good.append(e.type))
        self.bus.subscribe("flaky", ("ext",), flaky)
        self.assertTrue(self.bus.publish("ext.x", "one", key="k"))
        self.assertFalse(self.bus.publish("ext.x", "one", key="k"))
        self.bus.dispatch()
        self.assertEqual((good, seen), (["ext.x"], []))
        self.clock.now += 60
        self.bus.dispatch()
        self.assertEqual((good, seen), (["ext.x"], ["ext.x"]))


class TriageTest(Base):
    def test_outside_text_attached_to_a_goal_marks_its_next_steps(self):
        goal = self.goals.create(USER, "Переезд")
        self.model.answers = [plan({"n": 1, "title": "Ждать письмо", "do": "x", "kind": "wait",
                                    "wait_for": "time:2099-01-01 10:00"})]
        self.tick()
        self.bus.publish("mail.new", "Арендодатель | Договор", key="m1", untrusted=True)
        event = self.bus.store.due(self.clock())[0]
        self.model.answers = [json.dumps({"events": [{"id": event.id, "action": "attach", "goal": goal.id}]})]
        EventTriage(self.goals, self.model).handle([event])
        journal = [j["kind"] for j in self.goals.journal(goal.id)]
        self.assertIn("event_untrusted", journal)
        self.assertEqual(decide("act", "change", tainted=True), "ask")


class NotifierTest(unittest.TestCase):
    def test_quiet_hours_hold_messages_until_morning(self):
        from datetime import datetime

        hour = [2]
        sent = []
        notifier = Notifier(
            lambda *a: sent.append(a) or True,
            quiet="23:00-08:00",
            now=lambda user: datetime(2027, 1, 1, hour[0]),
        )
        self.assertFalse(notifier.notify(USER, "ночью"))
        notifier.flush()
        self.assertEqual(sent, [])
        hour[0] = 9
        self.assertEqual(notifier.flush(), 1)


if __name__ == "__main__":
    unittest.main()
