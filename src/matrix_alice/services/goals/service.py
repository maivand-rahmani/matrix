"""What the user may do with goals. Every change is a row, then the engine wakes."""

from __future__ import annotations

import re
import time

from ...core.autonomy import AUTONOMY_LEVELS
from ...core.goals import (
    ASK,
    GOAL_ACTIVE,
    GOAL_CANCELLED,
    GOAL_COMPLETED,
    GOAL_PAUSED,
    STEP_APPROVAL,
    STEP_DONE,
    STEP_PENDING,
    STEP_SKIPPED,
    STEP_WAITING,
    Goal,
    is_open,
    progress,
)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_ACTIVE = 20

_STATUS_WORDS = {
    GOAL_ACTIVE: ("идёт", "active"),
    GOAL_PAUSED: ("на паузе", "paused"),
    GOAL_COMPLETED: ("достигнута", "reached"),
    GOAL_CANCELLED: ("отменена", "cancelled"),
}
_STEP_MARKS = {
    "pending": "○", "approval": "❓", "running": "✱", "waiting": "⏳",
    "done": "✓", "failed": "✗", "skipped": "–",
}


class GoalError(ValueError):
    """Said to the user as it is."""


class GoalService:
    def __init__(self, store, *, clock=time.time):
        self.store = store
        self.clock = clock
        self.wake = lambda: None  # set by the runtime
        # Linked channel identities share their goals.
        self.canonical = lambda user_id: user_id

    # -- reading ----------------------------------------------------------

    def get(self, goal_id, user_id: str | None = None) -> Goal:
        try:
            goal = self.store.get(int(goal_id))
        except (TypeError, ValueError):
            goal = None
        if user_id is not None:
            user_id = self.canonical(user_id)
        if goal is None or (user_id is not None and goal.user_id != user_id):
            raise GoalError(f"Нет цели №{goal_id}.")
        return goal

    def list(self, user_id: str | None = None, *, closed: bool = False) -> list[Goal]:
        statuses = () if closed else (GOAL_ACTIVE, GOAL_PAUSED)
        if user_id is not None:
            user_id = self.canonical(user_id)
        return self.store.list(user_id, statuses)

    def steps(self, goal_id) -> list:
        return self.store.steps(goal_id)

    def journal(self, goal_id, limit: int = 20) -> list:
        return self.store.journal(goal_id, limit)

    def _open_steps(self, user_id, statuses) -> list:
        found = []
        for step in self.store.steps_where(statuses=statuses):
            goal = self.store.get(step.goal_id)
            if goal and goal.status == GOAL_ACTIVE and (
                user_id is None or goal.user_id == self.canonical(user_id)
            ):
                found.append((goal, step))
        return found

    def approvals(self, user_id=None) -> list:
        return self._open_steps(user_id, (STEP_APPROVAL,))

    def questions(self, user_id=None) -> list:
        return [(g, s) for g, s in self._open_steps(user_id, (STEP_WAITING,)) if s.kind == ASK]

    def line(self, goal: Goal, language: str = "ru") -> str:
        done, total = progress(self.store.steps(goal.id))
        word = _STATUS_WORDS[goal.status][language == "en"]
        count = f", {done}/{total}" if total else ""
        return f"№{goal.id} {goal.title} ({word}{count})"

    def describe(self, goal: Goal, language: str = "ru") -> str:
        en = language == "en"
        lines = [self.line(goal, language)]
        if goal.description:
            lines.append(goal.description)
        if goal.deadline:
            lines.append(("Deadline: " if en else "Срок: ") + goal.deadline)
        if goal.criteria:
            lines.append("Done when:" if en else "Готово, когда:")
            lines += [f"• {c}" for c in goal.criteria]
        if goal.summary:
            lines.append(goal.summary)
        steps = self.store.steps(goal.id)
        if steps:
            lines.append("Steps:" if en else "Шаги:")
            shown = [s for s in steps if is_open(s)] or steps[-5:]
            for step in shown[:12]:
                lines.append(f"{_STEP_MARKS.get(step.status, '○')} {step.number}. {step.title}")
        return "\n".join(lines)

    # -- changing ------------------------------------------------------------

    def _touch(self, goal_id, **changes) -> None:
        changes.setdefault("next_wake_at", 0.0)
        self.store.update(goal_id, **changes)
        self.wake()

    def create(self, user_id, title, description="", criteria=(), priority=2, deadline="") -> Goal:
        user_id = self.canonical(user_id)
        title = " ".join(str(title or "").split())
        if not title:
            raise GoalError("У цели должно быть название.")
        if len(self.store.list(user_id, (GOAL_ACTIVE,))) >= MAX_ACTIVE:
            raise GoalError(f"Уже {MAX_ACTIVE} активных целей: завершите или остановите какую-нибудь.")
        if deadline and not _DATE_RE.match(str(deadline)):
            raise GoalError("Срок в виде ГГГГ-ММ-ДД.")
        goal = self.store.add(
            Goal(
                id=0, user_id=user_id, title=title[:200],
                description=str(description or "").strip()[:2000],
                criteria=[str(c).strip()[:200] for c in criteria if str(c).strip()][:8],
                priority=max(1, min(3, int(priority or 2))),
                deadline=str(deadline or ""),
            )
        )
        self.store.log(goal.id, "created", title)
        self.wake()
        return goal

    def set_status(self, goal_id, action: str, user_id=None) -> Goal:
        goal = self.get(goal_id, user_id)
        status = {
            "pause": GOAL_PAUSED, "resume": GOAL_ACTIVE,
            "cancel": GOAL_CANCELLED, "complete": GOAL_COMPLETED,
        }.get(action)
        if status is None:
            raise GoalError("Действие: pause, resume, cancel, complete.")
        self.store.log(goal.id, "status", action)
        self._touch(goal.id, status=status)
        return self.get(goal.id)

    def update(self, goal_id, user_id=None, *, title="", description="", priority=0,
               deadline="", criteria=None, autonomy=None, direction="") -> Goal:
        goal = self.get(goal_id, user_id)
        changes = {}
        if title:
            changes["title"] = title[:200]
        if description:
            changes["description"] = description[:2000]
        if priority:
            changes["priority"] = max(1, min(3, int(priority)))
        if deadline:
            if not _DATE_RE.match(deadline):
                raise GoalError("Срок в виде ГГГГ-ММ-ДД.")
            changes["deadline"] = deadline
        if criteria is not None:
            changes["criteria"] = [str(c).strip()[:200] for c in criteria if str(c).strip()][:8]
        if autonomy is not None:
            if autonomy and autonomy not in AUTONOMY_LEVELS:
                raise GoalError("Уровень: " + ", ".join(AUTONOMY_LEVELS))
            changes["autonomy"] = autonomy
        if direction:
            self.store.log(goal.id, "direction", direction)
            # The plan was made for the old direction.
            for step in self.store.steps(goal.id):
                if step.status in (STEP_PENDING, STEP_APPROVAL):
                    self.store.update_step(step.id, status=STEP_SKIPPED)
        if changes:
            self.store.log(goal.id, "changed", ", ".join(changes))
        self._touch(goal.id, **changes)
        return self.get(goal.id)

    def _own_step(self, step_id, user_id):
        step = self.store.step(step_id)
        if step is None:
            raise GoalError("Такого шага нет.")
        return self.get(step.goal_id, user_id), step

    def approve(self, step_id, yes: bool, user_id=None) -> str:
        """The user's own answer to one step; it covers that step once."""
        goal, step = self._own_step(step_id, user_id)
        changes = {"status": STEP_PENDING, "approved": True} if yes else {"status": STEP_SKIPPED}
        if not self.store.update_step(step.id, only_status=STEP_APPROVAL, **changes):
            raise GoalError("Этот шаг уже не ждёт ответа.")
        word = "разрешил" if yes else "отклонил"
        self.store.log(goal.id, "decision", f"Пользователь {word} шаг «{step.title}»")
        self._touch(goal.id)
        return step.title

    def skip(self, step_id, user_id=None) -> str:
        """The user does not want to answer this question; go on without it."""
        goal, step = self._own_step(step_id, user_id)
        if step.kind != ASK or not self.store.update_step(
            step.id, only_status=STEP_WAITING, status=STEP_SKIPPED, finished_at=self.clock()
        ):
            raise GoalError("Этот вопрос уже не ждёт ответа.")
        self.store.log(goal.id, "decision", f"Пользователь пропустил вопрос «{step.title}»")
        self._touch(goal.id)
        return step.title

    def answer(self, step_id, text: str, user_id=None, *, tainted: bool = False) -> str:
        goal, step = self._own_step(step_id, user_id)
        text = str(text or "").strip()
        if not text:
            raise GoalError("Пустой ответ.")
        if step.kind != ASK or not self.store.update_step(
            step.id, only_status=STEP_WAITING, status=STEP_DONE,
            result=text[:2000], tainted=tainted, finished_at=self.clock(),
        ):
            raise GoalError("Этот вопрос уже не ждёт ответа.")
        self.store.log(goal.id, "answer", f"{step.title} → {text[:500]}")
        self._touch(goal.id)
        return goal.title
