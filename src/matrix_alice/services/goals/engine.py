"""Move every active goal forward: plan, run what may run, ask, review, finish."""

from __future__ import annotations

import threading
import time
from datetime import datetime

from ...core.autonomy import OFF, RUN, decide
from ...core.events import Event, matches
from ...core.goals import (
    ASK,
    GOAL_ACTIVE,
    GOAL_CANCELLED,
    GOAL_COMPLETED,
    GOAL_PAUSED,
    NODE,
    RESEARCH,
    SERVER,
    STEP_APPROVAL,
    STEP_DONE,
    STEP_FAILED,
    STEP_PENDING,
    STEP_RUNNING,
    STEP_SKIPPED,
    STEP_WAITING,
    THINK,
    WAIT,
    Step,
    effect_of,
    is_open,
    ready_steps,
    stranded_steps,
)
from ...core.goals.models import is_destructive
from ...core.preferences.model import timezone_from_name
from ...observability import log
from .executors import Busy, Unavailable

MAX_REVIEWS_PER_DAY = 12
RETRY_AFTER_ERROR_SEC = 1800.0
RUNNING_CHECK_SEC = 600.0
IDLE_CHECK_SEC = 86400.0
# The wake time of a goal being worked on; a change of it means "look again".
CLAIMED = 1.0


def parse_wait_time(value: str, tz) -> float:
    """``time:YYYY-MM-DD HH:MM`` as a timestamp, or 0."""
    kind, _, rest = str(value or "").partition(":")
    if kind != "time":
        return 0.0
    try:
        moment = datetime.strptime(rest.strip()[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return 0.0
    return moment.replace(tzinfo=tz).timestamp()


class GoalEngine:
    def __init__(self, goals, planner, executors, config, *, notify=lambda user_id, text, buttons=None: True,
                 timezone_name="Europe/Moscow", clock=time.time):
        self.goals = goals
        self.store = goals.store
        self.planner = planner
        self.executors = executors
        self.config = config
        self.notify = notify
        self.tz = timezone_from_name(timezone_name)
        self.clock = clock
        self._lock = threading.RLock()
        executors.done = self.finish_step

    # -- when to wake -----------------------------------------------------

    def level(self, goal) -> str:
        if self.config.autonomy == OFF:
            return OFF
        return goal.autonomy or self.config.autonomy

    def next_wake(self) -> float | None:
        if self.config.autonomy == OFF:
            return None
        times = [g.next_wake_at for g in self.store.list(statuses=(GOAL_ACTIVE,))]
        return min(times) if times else None

    def run_due(self) -> int:
        if self.config.autonomy == OFF:
            return 0
        now = self.clock()
        due = [g for g in self.store.list(statuses=(GOAL_ACTIVE,)) if g.next_wake_at <= now]
        for goal in due:
            try:
                self.advance(goal.id)
            except Exception as exc:
                log("goal failed to advance", goal.id, type(exc).__name__, str(exc)[:200])
                self.store.update(goal.id, next_wake_at=self.clock() + RETRY_AFTER_ERROR_SEC)
        return len(due)

    def _sleep(self, goal_id, at: float) -> None:
        self.store.sleep_goal(goal_id, at, claimed=CLAIMED)

    # -- one goal -----------------------------------------------------------

    def _active(self, goal_id):
        goal = self.store.get(goal_id)
        return goal if goal and goal.status == GOAL_ACTIVE else None

    def advance(self, goal_id) -> None:
        with self._lock:
            goal = self._active(goal_id)
            if goal is None:
                return
            level = self.level(goal)
            if level == OFF:
                self.store.update(goal.id, next_wake_at=self.clock() + IDLE_CHECK_SEC)
                return
            self.store.update(goal.id, next_wake_at=CLAIMED)
            steps = self.store.steps(goal.id)
            if not steps:
                if not self._plan(goal):
                    return
                steps = self.store.steps(goal.id)
            self._drop_stranded(goal, steps)
            self._time_waits(goal)
            steps = self.store.steps(goal.id)
            if not any(is_open(s) for s in steps):
                if not self._review(goal, steps):
                    return
            goal = self._active(goal_id)
            if goal is None:
                return
            self._start_ready(goal, level)
            self._schedule(goal_id)

    def _schedule(self, goal_id) -> None:
        now = self.clock()
        steps = self.store.steps(goal_id)
        open_steps = [s for s in steps if is_open(s)]
        times = [parse_wait_time(s.wait_for, self.tz) for s in open_steps if s.status == STEP_WAITING]
        times = [t for t in times if t]
        if any(s.status == STEP_RUNNING for s in open_steps):
            wake = now + RUNNING_CHECK_SEC
        elif any(s.status == STEP_PENDING for s in open_steps):
            wake = now + RUNNING_CHECK_SEC  # held back by a limit
        elif open_steps:
            wake = now + IDLE_CHECK_SEC  # an answer or an event wakes it sooner
        else:
            return  # the review chose the time
        self._sleep(goal_id, min([wake, *times]))

    def _plan(self, goal) -> bool:
        if not self.planner.available:
            self._sleep(goal.id, self.clock() + RETRY_AFTER_ERROR_SEC)
            return False
        plan = self.planner.plan(goal, self.store.journal(goal.id, 40))
        if self._active(goal.id) is None:
            return False
        if plan is None:
            self.store.log(goal.id, "error", "модель не дала план")
            self._sleep(goal.id, self.clock() + RETRY_AFTER_ERROR_SEC)
            return False
        if not goal.criteria and plan.criteria:
            self.store.update(goal.id, criteria=plan.criteria)
        if plan.summary:
            self.store.update(goal.id, summary=plan.summary)
        self._add_steps(goal, plan.steps, tainted=self._saw_untrusted(goal, []))
        self.store.log(goal.id, "plan", plan.summary or f"шагов: {len(plan.steps)}")
        return True

    def _add_steps(self, goal, steps: list, *, tainted: bool) -> None:
        known = {s.number for s in self.store.steps(goal.id)}
        for step in steps:
            if step.number in known:
                continue
            step.goal_id = goal.id
            step.tainted = tainted
            self.store.add_step(step)

    def _saw_untrusted(self, goal, steps: list) -> bool:
        """Whether anything the planner is shown was written by somebody else."""
        if goal.tainted or any(s.tainted and s.result for s in steps[-12:]):
            return True
        return any(j["kind"] == "event_untrusted" for j in self.store.journal(goal.id, 40))

    def _review(self, goal, steps) -> bool:
        """``True`` when there are new steps to start."""
        day = self.clock() - self.clock() % 86400
        if self.store.count_journal(goal.id, "review", day) >= MAX_REVIEWS_PER_DAY or not self.planner.available:
            self._sleep(goal.id, self.clock() + RETRY_AFTER_ERROR_SEC * 4)
            return False
        review = self.planner.review(goal, steps, self.store.journal(goal.id, 40))
        goal = self._active(goal.id)
        if goal is None:
            return False
        if review is None:
            self.store.log(goal.id, "error", "модель не дала оценку")
            self._sleep(goal.id, self.clock() + RETRY_AFTER_ERROR_SEC)
            return False
        self.store.log(goal.id, "review", review.summary or "проверка")
        if review.summary:
            self.store.update(goal.id, summary=review.summary)
        for step in steps:
            if step.number in review.drop and step.status == STEP_PENDING:
                self.store.update_step(step.id, status=STEP_SKIPPED, result="больше не нужен")
        met = review.criteria_met
        all_met = not goal.criteria or (len(met) >= len(goal.criteria) and all(met[: len(goal.criteria)]))
        if review.done and all_met and not review.steps and not review.question:
            self.store.update(goal.id, status=GOAL_COMPLETED)
            self.store.log(goal.id, "completed", review.summary)
            self.notify(goal.user_id, f"🎯 Цель достигнута: {goal.title}\n{review.summary}".strip(),
                        [[("↩️ Продолжить цель", f"gl:resume:{goal.id}")]])
            return False
        new_steps = list(review.steps)
        if review.question:
            number = max((s.number for s in [*steps, *new_steps]), default=0) + 1
            new_steps.append(Step(number=number, title=review.question, instructions=review.question, kind=ASK))
        if not new_steps:
            self._sleep(goal.id, self.clock() + review.next_check_hours * 3600)
            return False
        self._add_steps(goal, new_steps, tainted=self._saw_untrusted(goal, steps))
        return True

    def _drop_stranded(self, goal, steps) -> None:
        stranded = stranded_steps(steps)
        while stranded:
            for step in stranded:
                self.store.update_step(step.id, status=STEP_SKIPPED, result="предыдущий шаг не удался")
            stranded = stranded_steps(self.store.steps(goal.id))

    def _time_waits(self, goal) -> None:
        for step in self.store.steps(goal.id):
            if step.status == STEP_WAITING and step.kind == WAIT:
                at = parse_wait_time(step.wait_for, self.tz)
                if at and at <= self.clock():
                    self.store.update_step(step.id, status=STEP_DONE, result="время наступило",
                                           finished_at=self.clock())

    # -- starting -------------------------------------------------------------

    def _running(self) -> int:
        return len(self.store.steps_where(statuses=(STEP_RUNNING,)))

    def _may_start(self) -> bool:
        if self._running() >= int(self.config.limit("parallel_steps")):
            return False
        day = self.clock() - self.clock() % 86400
        return self.store.count_starts(day) < int(self.config.limit("steps_day"))

    def _start_ready(self, goal, level) -> None:
        for step in ready_steps(self.store.steps(goal.id)):
            if step.kind == ASK:
                self.store.update_step(step.id, status=STEP_WAITING)
                self.store.log(goal.id, "question", step.instructions)
                self.notify(goal.user_id, f"❔ Цель «{goal.title}»: {step.instructions}\n"
                            f"Ответьте здесь или командой /goals answer {step.id} ваш ответ.",
                            [[("Пропустить", f"gl:skip:{step.id}")]])
                continue
            if step.kind == WAIT:
                self.store.update_step(step.id, status=STEP_WAITING)
                continue
            if not step.approved and decide(
                level, effect_of(step), destructive=is_destructive(step), tainted=step.tainted
            ) != RUN:
                self._ask_approval(goal, step)
                continue
            if not self._may_start():
                return
            self._start(goal, step)

    def _ask_approval(self, goal, step) -> None:
        self.store.update_step(step.id, status=STEP_APPROVAL)
        reason = ""
        if step.tainted:
            reason = "\nСпрашиваю, потому что план учитывал чужой текст (письмо, страницу)."
        self.notify(
            goal.user_id,
            f"🔐 Цель «{goal.title}», шаг «{step.title}»:\n{step.instructions[:900]}{reason}",
            [[("✅ Разрешить", f"gl:ok:{step.id}"), ("✖️ Не надо", f"gl:no:{step.id}")]],
        )

    def _start(self, goal, step) -> None:
        # Marked first, so nothing can start it twice.
        if not self.store.update_step(step.id, only_status=STEP_PENDING, status=STEP_RUNNING,
                                      attempts=step.attempts + 1):
            return
        try:
            ref = self.executors.start(goal, step, self.store.steps(goal.id))
        except Busy:
            self.store.update_step(step.id, status=STEP_PENDING, attempts=step.attempts)
            return
        except Unavailable as exc:
            self.finish_step(step.id, False, str(exc), final=True)
            return
        except Exception as exc:
            log("goal step not started", step.id, type(exc).__name__, str(exc)[:200])
            self.finish_step(step.id, False, f"{type(exc).__name__}: {str(exc)[:300]}", final=True)
            return
        # A very fast step may already be finished.
        self.store.update_step(step.id, only_status=STEP_RUNNING, ref=ref)
        self.store.log(goal.id, "start", f"{step.number}. {step.title}")

    # -- results ----------------------------------------------------------

    def finish_step(self, step_id, ok: bool, result: str = "", tainted: bool = False, *, final=False) -> None:
        with self._lock:
            self._finish_step(step_id, ok, result, tainted, final)

    def _finish_step(self, step_id, ok, result, tainted, final) -> None:
        step = self.store.step(step_id)
        if step is None or step.status not in (STEP_RUNNING, STEP_WAITING):
            return
        goal = self.store.get(step.goal_id)
        # Looking and thinking are safe to try again; work is never repeated.
        if not ok and not final and step.kind in (THINK, RESEARCH) and step.attempts < 2:
            self.store.update_step(step.id, status=STEP_PENDING, ref="")
        else:
            self.store.update_step(
                step.id, status=STEP_DONE if ok else STEP_FAILED, result=str(result)[:6000],
                tainted=step.tainted or tainted, finished_at=self.clock(),
            )
            self.store.log(goal.id, "result", f"{step.number}. {step.title}: {'готово' if ok else 'не вышло'}")
            if tainted:
                self.store.update(goal.id, tainted=True)
            if step.kind in (SERVER, NODE) and goal.status == GOAL_ACTIVE:
                mark = "✓" if ok else "✗"
                self.notify(goal.user_id, f"{mark} Цель «{goal.title}»: {step.title}\n{str(result)[:700]}".strip())
        self.store.update(goal.id, next_wake_at=0.0)
        self.goals.wake()

    def halt(self) -> int:
        """Stop work that is no longer wanted: autonomy off, goal paused or cancelled."""
        stopped = 0
        with self._lock:
            for step in self.store.steps_where(statuses=(STEP_RUNNING,)):
                goal = self.store.get(step.goal_id)
                if goal is None or (self.config.autonomy != OFF and goal.status not in (GOAL_PAUSED, GOAL_CANCELLED)):
                    continue
                # The ref stays, so a late result is recognised and ignored.
                if not self.store.update_step(
                    step.id, only_status=STEP_RUNNING, status=STEP_FAILED,
                    result="остановлено вами", finished_at=self.clock(),
                ):
                    continue
                try:
                    self.executors.stop(goal, step)
                except Exception as exc:
                    log("goal step not stopped", step.id, type(exc).__name__)
                self.store.log(goal.id, "result", f"{step.number}. {step.title}: остановлено")
                stopped += 1
        return stopped

    def on_event(self, event: Event) -> None:
        """Steps that waited for this now go on."""
        for step in self.store.steps_where(statuses=(STEP_WAITING,)):
            if step.kind != WAIT or not matches(event, step.wait_for):
                continue
            goal = self.store.get(step.goal_id)
            if goal is None or (event.user_id and event.user_id != goal.user_id):
                continue
            self.finish_step(step.id, True, event.subject, event.untrusted)

    def on_task(self, event: Event) -> None:
        if event.payload.get("channel") != "goal":
            return
        self._on_ref(f"task:{event.payload.get('number')}", event)

    def on_job(self, event: Event) -> None:
        self._on_ref(f"job:{event.payload.get('job')}", event)

    def _on_ref(self, ref: str, event: Event) -> None:
        steps = self.store.steps_where(ref=ref)
        if not steps:
            if event.payload.get("expected"):
                raise LookupError(ref)  # the step is still being recorded: retried
            return
        for step in steps:
            self.finish_step(
                step.id, bool(event.payload.get("ok")), str(event.payload.get("result") or ""),
                event.untrusted, final=True,
            )

    def on_deadline(self, event: Event) -> None:
        goal = self._active(event.payload.get("goal"))
        if goal is not None:
            self.store.log(goal.id, "event", event.subject)
            self.store.update(goal.id, next_wake_at=0.0)
            self.notify(goal.user_id, f"⏰ {event.subject}")

    # -- after a restart --------------------------------------------------

    def recover(self, running_tasks=()) -> int:
        """Decide what to do with steps that were running when we stopped."""
        recovered = 0
        live = {f"task:{n}" for n in running_tasks}
        for step in self.store.steps_where(statuses=(STEP_RUNNING,)):
            if step.ref in live or step.ref.startswith("job:"):
                continue  # still followed: a resumed task, or a stored device job
            recovered += 1
            if step.kind in (THINK, RESEARCH):
                self.store.update_step(step.id, status=STEP_PENDING, ref="")
            else:
                # It may have done its work already, so never repeat it unasked.
                self.store.update_step(step.id, status=STEP_APPROVAL, ref="", approved=False)
                goal = self.store.get(step.goal_id)
                self.notify(
                    goal.user_id,
                    f"⚠️ Цель «{goal.title}»: шаг «{step.title}» прервался перезапуском, "
                    "и я не знаю, успел ли он выполниться. Запустить ещё раз?",
                    [[("🔁 Запустить", f"gl:ok:{step.id}"), ("✖️ Нет", f"gl:no:{step.id}")]],
                )
            self.store.update(step.goal_id, next_wake_at=0.0)
        return recovered
