"""Long-term memory."""

from __future__ import annotations

from ....core.brain.tools import ACCESS_WRITE, Tool, text_param


def build(deps) -> list:
    memory = deps.memory
    if memory is None:
        return []

    def remember(context, arguments):
        saved = memory.remember(context.user_id, arguments["fact"])
        return "Запомнила." if saved else "Не удалось запомнить."

    def recall(context, arguments):
        query = str(arguments.get("query") or "")
        if not query:
            known = memory.facts_text(context.user_id) or "Фактов пока нет."
            notes = memory.knowledge(context.user_id, ("note",), limit=20)
            if notes:
                known += "\nТвои заметки:\n" + "\n".join(f"- {n['content']}" for n in notes)
            return known
        facts = memory.search_facts(context.user_id, query, limit=10)
        return "\n".join(str(f.get("content")) for f in facts) or "Ничего не нашла."

    def forget(context, arguments):
        count = memory.forget(context.user_id, arguments["query"])
        return f"Забыла записей: {count}."

    def search_history(context, arguments):
        rows = memory.find_history(context.user_id, arguments["query"])
        lines = [f"{row.get('role')}: {row.get('content')}" for row in rows]
        return "\n".join(lines) or "В истории ничего нет."

    return [
        Tool(
            name="remember",
            description="Сохранить в долгую память факт, который пригодится потом.",
            parameters={"fact": text_param("Факт одним предложением")},
            required=("fact",),
            run=remember,
            access=ACCESS_WRITE,
            status="Запоминаю",
            status_en="Saving that",
        ),
        Tool(
            name="recall",
            description="Что ты помнишь о пользователе; query пустой вернёт всё.",
            parameters={"query": text_param("О чём вспомнить")},
            run=recall,
            status="Вспоминаю",
            status_en="Remembering",
        ),
        Tool(
            name="forget",
            description="Удалить из памяти факты, содержащие query.",
            parameters={"query": text_param("Часть текста факта")},
            required=("query",),
            run=forget,
            access=ACCESS_WRITE,
            status="Забываю",
            status_en="Forgetting that",
        ),
        Tool(
            name="search_history",
            description="Поиск по прошлым разговорам.",
            parameters={"query": text_param("Слова для поиска")},
            required=("query",),
            run=search_history,
            status="Ищу в истории",
            status_en="Searching our history",
        ),
    ]
