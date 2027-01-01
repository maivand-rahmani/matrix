# Управление Matrix 0.2

Одни и те же действия есть в терминале и в Telegram. Оба пишут в одну базу,
поэтому изменения видны сразу, без перезапуска.

```bash
matrix-alice help                   # в контейнере: python3 -m matrix_alice help
PYTHONPATH=src python3 -m matrix_alice goals
docker compose exec app python3 -m matrix_alice models
```

В Telegram: `/goals`, `/models`, `/autonomy`, `/nodes`, `/ext`, `/matrix`, а
также кнопки «Цели» и «Matrix» на главном экране. Управление доступно только
владельцу в личном чате.

## Цели

```
goals add Название | описание | критерий; критерий
goals · goals show 1 · goals journal 1
goals pause|resume|done|cancel 1
goals direction 1 новое направление
goals priority 1 1 · goals deadline 1 2027-03-01 · goals auto 1 act
goals answer <шаг> ответ · goals ok <шаг> · goals no <шаг>
```

Цель можно поставить и обычной фразой в чате. Разрешить шаг можно только
кнопкой или командой: у модели такого инструмента нет.

## Модели и провайдеры

```
providers                                  # кто готов
providers key anthropic                    # ключ вводится скрыто, только на сервере
providers add mylab openai http://10.0.0.5:8000/v1 local
models                                     # какая модель у какого процесса
models list openrouter claude
models set planning anthropic/claude-opus-5-6 high
models set all ollama/qwen3
models fallback dialogue openrouter/...,opencode-go/...
models paid on|off                         # разрешить платные запасные модели
models test planning
usage 7
```

Роли: `dialogue`, `tools`, `reasoning`, `planning`, `autonomy`, `research`,
`watch`, `triage`, `summary`, `memory`, `agent`, `vision`, `stt`, `tts`. Роль
без своей настройки берёт настройку «родительской».

ChatGPT Plus/Pro: вход делается в самой OpenCode на сервере (`opencode`, затем
`/connect` → OpenAI), после этого `models set summary chatgpt/<модель>`. Такой
путь подходит для текстовых ролей и задач агента, но не для диалога с
инструментами Matrix. Подписку Claude сторонним программам использовать нельзя:
для Anthropic нужен API-ключ.

## Самостоятельность и лимиты

```
autonomy                 # off · observe · assist · act
autonomy off             # остановить всю фоновую работу, включая идущие шаги целей
limits                   # токены и деньги в сутки, шаги в сутки, параллельность
limits cost_usd_day 2
executor node:laptop     # кто делает долгие серверные шаги
```

## Память, события, история

```
memory · memory notes · memory disputed · memory confirm 5 · memory forget 5
events · events repos add владелец/репозиторий
matrix-alice events token            # GitHub-токен, скрытый ввод
status · history
```

## Секреты

Ключи лежат в `secrets.json` рядом с базой (права 0600) или в `.env`. Их нельзя
задать или посмотреть из чата, они не попадают в журнал изменений и экспорт.

## Границы защиты

Подтверждения решаются кодом, а не моделью, но это барьер, а не песочница.
OpenCode, расширения и команды на устройствах работают с теми правами, которые
есть у их пользователя в системе. Если исполнителю доступна база Matrix, он
технически может изменить и настройки.
