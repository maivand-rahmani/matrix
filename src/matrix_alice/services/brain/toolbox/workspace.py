"""Skills: the user's own how-to files."""

from __future__ import annotations

from ....core.brain.tools import ACCESS_WRITE, Tool, text_param


def build(deps) -> list:
    workspace = deps.workspace
    if workspace is None:
        return []

    def read_skill(context, arguments):
        return workspace.read_skill(arguments["name"]) or "Такого навыка нет."

    def save_skill(context, arguments):
        workspace.save_skill(arguments["name"], arguments["content"])
        return f"Навык {arguments['name']} сохранён."

    return [
        Tool(
            name="read_skill",
            description="Открыть инструкцию навыка из списка навыков.",
            parameters={"name": text_param("Имя навыка")},
            required=("name",),
            run=read_skill,
            status="Открываю навык",
            status_en="Opening a skill",
        ),
        Tool(
            name="save_skill",
            description=(
                "Сохранить навык: порядок действий на будущее. Только когда "
                "пользователь просит научиться или запомнить, как что-то делать."
            ),
            parameters={
                "name": text_param("Латиницей через дефис"),
                "content": text_param("Markdown: заголовок и шаги"),
            },
            required=("name", "content"),
            run=save_skill,
            access=ACCESS_WRITE,
            status="Сохраняю навык",
            status_en="Saving a skill",
        ),
    ]
