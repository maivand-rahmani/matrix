"""Long goals, the agent's own notes and the user's devices.

There is deliberately no tool that approves a goal's step: only the user can,
with a button or a command, so no text the model read can do it for them.
"""

from __future__ import annotations

import time

from ....core.brain.tools import (
    ACCESS_HOST,
    ACCESS_WRITE,
    Tool,
    choice_param,
    int_param,
    text_param,
)
from ....core.nodes import JOB_DONE, OPEN_JOBS
from ...goals import GoalError
from ...nodes import NodeError


def build(deps) -> list:
    tools: list = []
    if deps.goals is not None:
        tools += _goal_tools(deps.goals)
    if deps.memory is not None:
        tools += _note_tools(deps.memory)
    if deps.nodes is not None:
        tools += _node_tools(deps.nodes)
    return tools


def _said(work):
    """Run a goal action and answer with what went wrong in plain words."""

    def run(context, arguments):
        try:
            return work(context, arguments)
        except GoalError as exc:
            return str(exc)

    return run


def _goal_tools(goals) -> list:
    def create(context, arguments):
        criteria = [c for c in str(arguments.get("criteria") or "").split(";") if c.strip()]
        goal = goals.create(
            context.user_id,
            arguments["title"],
            arguments.get("description") or "",
            criteria,
            arguments.get("priority") or 2,
            arguments.get("deadline") or "",
        )
        return (
            f"Цель №{goal.id} записана. План составлю и начну сама в фоне; "
            "что требует разрешения, спрошу."
        )

    def show(context, arguments):
        if arguments.get("goal"):
            goal = goals.get(arguments["goal"], context.user_id)
            journal = "\n".join(j["text"] for j in goals.journal(goal.id, 8))
            return f"{goals.describe(goal)}\n\nПоследнее:\n{journal}"
        lines = [goals.line(g) for g in goals.list(context.user_id)]
        for goal, step in goals.questions(context.user_id):
            lines.append(f"Вопрос по цели №{goal.id} (шаг {step.id}): {step.instructions}")
        for goal, step in goals.approvals(context.user_id):
            lines.append(f"Ждёт разрешения по цели №{goal.id}: {step.title} (кнопки в чате)")
        return "\n".join(lines) or "Долгих целей нет."

    def change(context, arguments):
        number, action = arguments["goal"], str(arguments["action"])
        value = str(arguments.get("value") or "").strip()
        if action in ("pause", "resume", "cancel", "complete"):
            goal = goals.set_status(number, action, context.user_id)
        elif action in ("direction", "deadline", "priority", "description", "title"):
            if not value:
                return "Нужно значение."
            goal = goals.update(number, context.user_id, **{action: value})
        else:
            return "Не понимаю действие."
        return goals.line(goal)

    def answer(context, arguments):
        title = goals.answer(
            arguments["step"], arguments["text"], context.user_id, tainted=context.tainted
        )
        return f"Ответ записан, продолжаю цель «{title}»."

    return [
        Tool(
            name="create_goal",
            description=(
                "Записать долгую цель пользователя (на дни и недели), которую ты будешь "
                "сама вести. Для разового дела используй задачу или напоминание."
            ),
            parameters={
                "title": text_param("Цель одной строкой"),
                "description": text_param("Подробности и ограничения словами пользователя"),
                "criteria": text_param("Когда считать достигнутой; несколько через ;"),
                "priority": int_param("1 важная, 2 обычная, 3 когда-нибудь"),
                "deadline": text_param("Срок ГГГГ-ММ-ДД, если назван"),
            },
            required=("title",),
            run=_said(create),
            access=ACCESS_WRITE,
            status="Записываю цель",
            status_en="Saving the goal",
        ),
        Tool(
            name="list_goals",
            description="Долгие цели, их шаги, вопросы и что ждёт разрешения.",
            parameters={"goal": int_param("Номер цели, чтобы увидеть подробно")},
            run=_said(show),
            status="Смотрю цели",
            status_en="Checking the goals",
        ),
        Tool(
            name="change_goal",
            description=(
                "Изменить цель по просьбе пользователя: остановить, продолжить, отменить, "
                "завершить, задать новое направление, срок, важность, название."
            ),
            parameters={
                "goal": int_param("Номер цели"),
                "action": choice_param(
                    "Что сделать", "pause", "resume", "cancel", "complete",
                    "direction", "deadline", "priority", "description", "title",
                ),
                "value": text_param("Новое значение, если нужно"),
            },
            required=("goal", "action"),
            run=_said(change),
            access=ACCESS_WRITE,
            status="Меняю цель",
            status_en="Updating the goal",
        ),
        Tool(
            name="answer_goal_question",
            description="Передать в цель ответ пользователя на вопрос, который по ней задан.",
            parameters={
                "step": int_param("Номер шага из вопроса"),
                "text": text_param("Ответ пользователя"),
            },
            required=("step", "text"),
            run=_said(answer),
            access=ACCESS_WRITE,
            status="Записываю ответ",
            status_en="Saving your answer",
        ),
    ]


def _note_tools(memory) -> list:
    def note(context, arguments):
        saved = memory.observe(
            context.user_id,
            arguments["text"],
            kind="note",
            trust="external" if context.tainted else "inferred",
            subject=arguments.get("subject") or "",
        )
        return "Записала в заметки." if saved else "Такая заметка уже есть."

    return [
        Tool(
            name="note",
            description=(
                "Твоя рабочая заметка на будущее: что ты заметила или решила по ходу дела. "
                "Это не факт о пользователе; факт по его просьбе сохраняет remember."
            ),
            parameters={
                "text": text_param("Заметка одним-двумя предложениями"),
                "subject": text_param("Проект или тема"),
            },
            required=("text",),
            run=note,
            access=ACCESS_WRITE,
            status="Делаю заметку",
            status_en="Taking a note",
        ),
    ]


WAIT_FOR_DEVICE_SEC = 45.0


def _node_tools(nodes) -> list:
    def listing(context, arguments):
        rows = nodes.describe()
        return "\n".join(
            f"{r['name']} ({r['state']}, {r['platform']}): {', '.join(r['allowed'])}" for r in rows
        ) or "Подключённых устройств нет."

    def run(context, arguments):
        capability = str(arguments["capability"])
        try:
            device = nodes.choose(capability, str(arguments.get("node") or ""))
            online = nodes.online(device)
            number = nodes.submit(
                capability,
                {"task": str(arguments.get("input") or "")},
                node=device.name,
                user_id=context.user_id,
                announce=not online,
            )
        except NodeError as exc:
            return str(exc)
        if not online:
            return (
                f"«{device.name}» не в сети. Задание №{number} выполню, когда появится, "
                "и напишу результат."
            )
        deadline = time.monotonic() + WAIT_FOR_DEVICE_SEC
        while time.monotonic() < deadline and not context.cancelled():
            job = nodes.store.job(number)
            if job.status not in OPEN_JOBS:
                break
            time.sleep(0.5)
        if nodes.announce(number):
            return f"Задание №{number} ещё идёт на «{device.name}», результат напишу отдельно."
        job = nodes.store.job(number)
        outcome = "готово" if job.status == JOB_DONE else f"не вышло ({job.status})"
        text = f"«{device.name}», {outcome}:\n{job.result[:6000]}"
        if job.artifact:
            text += f"\nФайл на сервере: {job.artifact}"
        return text

    return [
        Tool(
            name="list_nodes",
            description="Устройства пользователя: в сети ли они и что им разрешено.",
            run=listing,
            status="Смотрю устройства",
            status_en="Checking your devices",
        ),
        Tool(
            name="run_on_node",
            description=(
                "Выполнить действие на устройстве пользователя. capability: system.info, "
                "files.read (input: полный путь), shell (input: команда), opencode "
                "(input: поручение) или command:имя. Только разрешённое для устройства."
            ),
            parameters={
                "capability": text_param("Действие"),
                "input": text_param("Путь, команда или поручение"),
                "node": text_param("Имя устройства; пусто — выберу сама"),
            },
            required=("capability",),
            run=run,
            access=ACCESS_HOST,
            untrusted=True,
            status="Отправляю на устройство",
            status_en="Sending it to your device",
        ),
    ]
