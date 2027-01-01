"""What is in progress right now, for the agent's prompt."""

from __future__ import annotations

MAX_GOALS = 6


def working_memory(goals, user_id: str) -> str:
    lines = [goals.line(goal) for goal in goals.list(user_id)[:MAX_GOALS]]
    for goal, step in goals.questions(user_id)[:3]:
        lines.append(f"Жду ответа (шаг {step.id}, цель №{goal.id}): {step.instructions[:200]}")
    for goal, step in goals.approvals(user_id)[:3]:
        lines.append(f"Жду разрешения кнопкой (цель №{goal.id}): {step.title}")
    return "\n".join(lines)
