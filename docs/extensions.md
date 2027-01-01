# Расширения

Расширение это папка в `data/extensions/<id>/` с файлом `extension.json`. Ядро
менять не нужно. Новое расширение выключено; при включении Matrix показывает всё,
что оно просит, а после изменения манифеста выключает его до нового согласия.

```
ext · ext show weather · ext enable weather · ext check weather · ext disable weather
ext set weather city Казань              # обычная настройка
matrix-alice ext secret weather API_KEY  # ключ, скрытый ввод на сервере
```

## Манифест (API версии 1)

```json
{
  "api": 1,
  "id": "weather",
  "name": "Погода у моря",
  "version": "1.0.0",
  "command": ["python3", "main.py"],
  "timeout": 30,
  "permissions": {"secrets": ["API_KEY"], "network": true},
  "tools": [
    {"name": "tide", "description": "Прилив сегодня", "access": "read",
     "parameters": {"place": {"type": "string", "description": "Место"}},
     "required": ["place"]}
  ],
  "trigger": {"every_minutes": 30}
}
```

| Раздел | Что даёт |
|---|---|
| `tools` | инструменты агента; `access`: `read`, `write` или `host` (по умолчанию, спрашивает при опасном) |
| `mcp` | `{"command": [...], "access": "host"}`: инструменты MCP-сервера по stdio |
| `trigger` | источник событий, запускается не чаще раза в 5 минут |
| `worker` | исполнитель долгих шагов целей: `executor ext:<id>` |
| `channel` | постоянно работающая программа-канал; получает `MATRIX_API_URL` и `MATRIX_API_TOKEN` |
| `provider` | свой провайдер моделей: `kind`, `base_url`, `billing`, `secret` |
| `skill` | файл навыка, копируется в `workspace/skills/<id>/` |

## Протокол программы

Matrix запускает `command` в папке расширения, передаёт один JSON в stdin и ждёт
один JSON из stdout. Язык любой (в Docker-образе есть только Python).

| `action` | Вход | Ответ |
|---|---|---|
| `call` | `tool`, `arguments` | `{"result": "текст"}` |
| `poll` | `state` | `{"events": [{"type", "subject", "key", "payload"}], "state": {...}}` |
| `run` | `task` | `{"result": "текст"}` |
| `check` | | `{"result": "что проверено"}` |

Во всех запросах есть `api` и `settings`. Ошибка: `{"ok": false, "error": "…"}`
или ненулевой код выхода. Программа получает только минимальное окружение и свои
ключи. Это не песочница: она работает с правами Matrix, включайте только то, чему
доверяете.

## API для внешних программ

Включается переменной `MATRIX_API_TOKEN`, все запросы с
`Authorization: Bearer <токен>`.

- `POST /events/v1` `{"type": "deploy", "subject": "…", "key": "уникально"}`:
  событие `api.deploy`. Цель может ждать его (`wait_for`), повтор с тем же `key`
  игнорируется. Содержимое считается чужим текстом.
- `POST /channel/v1/message` `{"text": "…"}`: сообщение агенту от имени
  владельца, ответ `{"text", "needs_confirmation"}`. Канал должен передавать
  только сообщения самого владельца: тот, чьи слова туда попадут, говорит с
  агентом как вы. `"untrusted": true` отмечает пересланный чужой текст.

Навыки из `workspace/skills/`, Python-инструменты из `PLUGINS_DIR` и встроенные
инструменты работают как раньше.
