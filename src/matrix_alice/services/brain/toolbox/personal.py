"""Reminders, scheduled agent work and the to-do list."""

from __future__ import annotations

import time
from datetime import datetime

from ....core.brain.tools import (
    ACCESS_WRITE,
    Tool,
    choice_param,
    int_param,
    text_param,
)
from ....core.planning import next_occurrence
from ....core.preferences.model import timezone_from_name

_LOCAL_FORMAT = "%Y-%m-%d %H:%M"
_REPEATS = ("none", "daily", "weekdays", "weekly")


def _local_time(value: str, tz) -> datetime:
    parsed = datetime.strptime(str(value).strip().replace("T", " ")[:16], _LOCAL_FORMAT)
    return parsed.replace(tzinfo=tz)


def _show(timestamp, tz) -> str:
    return datetime.fromtimestamp(float(timestamp), tz).strftime(_LOCAL_FORMAT)


def build(deps) -> list:
    personal = deps.personal
    if personal is None:
        return []
    store = personal.store

    def scope(context):
        tz_name = personal.tz_name_for(context.user_id)
        return personal._uid(context.user_id), tz_name, timezone_from_name(tz_name)

    def add_reminder(context, arguments):
        uid, tz_name, tz = scope(context)
        when = _local_time(arguments["at"], tz)
        repeat = str(arguments.get("repeat") or "none")
        if repeat not in _REPEATS:
            return "repeat: " + ", ".join(_REPEATS)
        kind = "once" if repeat == "none" else repeat
        time_of_day = "" if kind == "once" else when.strftime("%H:%M")
        weekdays = (when.weekday(),) if kind == "weekly" else ()
        run_at = when.timestamp()
        if run_at <= time.time():
            if kind == "once":
                return "Это время уже прошло."
            run_at = next_occurrence(
                {"kind": kind, "time_of_day": time_of_day, "weekdays": weekdays},
                time.time(),
                tz_name,
            )
        action = "agent" if arguments.get("action") == "agent" else "notify"
        number = store.add_reminder(
            uid,
            arguments["text"],
            kind,
            run_at,
            time_of_day=time_of_day,
            weekdays=weekdays,
            action_kind=action,
        )
        return f"Напоминание №{number} на {_show(run_at, tz)}."

    def list_reminders(context, arguments):
        uid, _, tz = scope(context)
        lines = [
            f"№{row['id']} {_show(row['next_run_at'], tz)} "
            f"[{row['kind']}, {row['action_kind']}] {row['text']}"
            for row in store.list_reminders(uid)
        ]
        return "\n".join(lines) or "Напоминаний нет."

    def cancel_reminder(context, arguments):
        uid, _, _ = scope(context)
        removed = store.remove_reminder(uid, reminder_id=arguments["number"])
        return "Удалила." if removed else "Такого напоминания нет."

    def add_todo(context, arguments):
        uid, _, _ = scope(context)
        return f"Добавила дело №{store.add_todo(uid, arguments['text'])}."

    def list_todos(context, arguments):
        uid, _, _ = scope(context)
        lines = [f"№{row['id']} {row['text']}" for row in store.list_todos(uid)]
        return "\n".join(lines) or "Список дел пуст."

    def complete_todo(context, arguments):
        uid, _, _ = scope(context)
        done = store.complete_todo_by_id(uid, arguments["number"])
        return "Отметила выполненным." if done else "Такого дела нет."

    number = {"number": int_param("Номер из списка")}
    at = text_param("Местное время пользователя: ГГГГ-ММ-ДД ЧЧ:ММ")
    tools = [
        Tool(
            name="add_reminder",
            description=(
                "Напоминание или задача по расписанию. action=notify пришлёт текст, "
                "action=agent выполнит text как поручение в это время."
            ),
            parameters={
                "at": at,
                "text": text_param("Что напомнить или что сделать"),
                "repeat": choice_param("Повтор", *_REPEATS),
                "action": choice_param("Что сделать в это время", "notify", "agent"),
            },
            required=("at", "text"),
            run=add_reminder,
            access=ACCESS_WRITE,
            status="Ставлю напоминание",
            status_en="Setting a reminder",
        ),
        Tool(
            name="list_reminders",
            description="Активные напоминания и задачи по расписанию.",
            run=list_reminders,
        ),
        Tool(
            name="cancel_reminder",
            description="Удалить напоминание по номеру.",
            parameters=number,
            required=("number",),
            run=cancel_reminder,
            access=ACCESS_WRITE,
        ),
        Tool(
            name="add_todo",
            description="Добавить в список дел.",
            parameters={"text": text_param("Дело")},
            required=("text",),
            run=add_todo,
            access=ACCESS_WRITE,
        ),
        Tool(name="list_todos", description="Список дел.", run=list_todos),
        Tool(
            name="complete_todo",
            description="Отметить дело выполненным.",
            parameters=number,
            required=("number",),
            run=complete_todo,
            access=ACCESS_WRITE,
        ),
    ]
    return tools
