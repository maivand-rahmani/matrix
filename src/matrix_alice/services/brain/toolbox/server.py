"""Work on the server, done by OpenCode in the background."""

from __future__ import annotations

from ....core.brain.tools import (
    ACCESS_HOST,
    ACCESS_WRITE,
    Tool,
    bool_param,
    choice_param,
    int_param,
    text_param,
)


def build(deps) -> list:
    tools = []
    tasks = deps.tasks
    if tasks is not None:

        def run_on_server(context, arguments):
            number = tasks.start(
                context.user_id,
                context.channel,
                str(arguments["task"]),
                effort=str(arguments.get("effort") or "normal"),
                say=context.say,
                model=context.extra.get("task_model"),
                agent=context.extra.get("task_agent", ""),
            )
            return (
                f"Задача №{number} запущена в фоне. Результат придёт пользователю сам."
            )

        tools += [
            Tool(
                name="run_on_server",
                description=(
                    "Поручить OpenCode работу на сервере: проверки, логи, сервисы, "
                    "код, проекты, поиск в интернете. Идёт в фоне."
                ),
                parameters={
                    "task": text_param("Полное поручение со всеми деталями"),
                    "effort": choice_param("Сложность", "normal", "deep"),
                    "destructive": bool_param(
                        "true, если что-то удаляется, останавливается, "
                        "перезапускается, перезаписывается или публикуется"
                    ),
                },
                required=("task", "destructive"),
                run=run_on_server,
                access=ACCESS_HOST,
                status="Передаю задачу OpenCode",
                status_en="Handing this to OpenCode",
            ),
            Tool(
                name="task_status",
                description="Фоновые задачи: что идёт, что готово, результат по номеру.",
                parameters={"number": int_param("Номер задачи; пусто: список")},
                run=lambda context, arguments: tasks.status(
                    context.user_id, arguments.get("number")
                ),
            ),
            Tool(
                name="cancel_task",
                description="Остановить фоновую задачу.",
                parameters={"number": int_param("Номер задачи")},
                required=("number",),
                run=lambda context, arguments: tasks.cancel(
                    context.user_id, arguments["number"]
                ),
                access=ACCESS_WRITE,
            ),
        ]
    if deps.monitor is not None:
        tools.append(
            Tool(
                name="opencode_sessions",
                description="Какие работы и сессии OpenCode идут или недавно закончились.",
                run=lambda context, arguments: deps.monitor.format_status(),
                status="Смотрю сессии OpenCode",
                status_en="Looking at OpenCode sessions",
            )
        )
    return tools
