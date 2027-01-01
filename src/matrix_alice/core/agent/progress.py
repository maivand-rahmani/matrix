"""Turn recent OpenCode messages into a short spoken progress status."""

from __future__ import annotations

import json

from ..dialogue.prompts import DEFAULT_SECOND_SSH


def describe_progress(messages, command, second_ssh: str = DEFAULT_SECOND_SSH):
    """Turn recent agent activity into a short spoken status."""
    cmd = (command or "").lower()
    main_words = (
        "основн", "главн", "мейн", "main", "vps", "этот сервер",
        "наш сервер", "matrix",
    )
    second_words = (
        "второй", "второго", "другой сервер", "нидерланд", "старый vps",
        "old vps",
    )
    second_host = second_ssh.rpartition("@")[2].lower()
    wants_main = any(w in cmd for w in main_words)
    wants_second = any(w in cmd for w in second_words)
    server_label = (
        "втором сервере"
        if wants_second and not wants_main
        else "основном сервере"
    )

    tool = ""
    text = ""
    for msg in messages:
        if msg.get("type") != "assistant":
            continue
        for c in msg.get("content", []) or []:
            ctype = c.get("type")
            if ctype == "tool":
                name = c.get("name") or "tool"
                state = c.get("state") or {}
                status = state.get("status")
                inp = json.dumps(state.get("input") or {}, ensure_ascii=False).lower()
                is_second = "ssh " in inp or bool(second_host and second_host in inp)
                is_main = not is_second
                label = "втором сервере" if is_second else (
                    "основном сервере" if is_main else server_label
                )

                if status in ("running", "pending", "started", "queued") or not status:
                    tool = name
                    if is_second:
                        return "Подключаюсь ко второму серверу и выполняю команду."
                    if "docker" in inp:
                        return f"Проверяю контейнеры на {label}."
                    if "journalctl" in inp or "systemctl" in inp or "log" in inp:
                        return f"Смотрю логи и состояние сервисов на {label}."
                    if "df" in inp or "free" in inp or "uptime" in inp or "top" in inp or "ps " in inp:
                        return f"Собираю показатели на {label}."
                    if name in ("shell", "bash", "terminal"):
                        return f"Выполняю команду на {label}."
                elif status == "completed" and not tool:
                    tool = name
            elif ctype == "text" and not text:
                t = (c.get("text") or "").strip()
                if t:
                    text = t

    if tool in ("websearch", "web_search", "search", "browser"):
        return "Ищу информацию в интернете."
    if tool in ("webfetch", "fetch"):
        return "Открываю источники и проверяю данные."
    if tool in ("shell", "bash", "terminal"):
        if any(w in cmd for w in ("сервер", "диск", "памят", "контейнер", "docker", "лог", "сервис", "аптайм", "нагруз", "процесс")):
            return f"Проверяю состояние на {server_label}."
        return "Выполняю команду."
    if tool in ("read", "grep", "glob", "ls"):
        return "Изучаю файлы и данные."
    if text:
        return "Обрабатываю результат и готовлю ответ."
    if wants_second and not wants_main:
        return "Работаю со вторым сервером."
    if wants_main:
        return "Работаю с основным сервером."
    return "Ещё работаю над задачей."
