# alisa-ai — Matrix Alice (Матрикс)

Личный ИИ-агент, который вы запускаете у себя. Говорить с ним можно в
**Telegram** и через **Алису** (Яндекс Станция, голосовой навык). Обычные
запросы решает быстрая модель OpenCode Go, а работу на сервере и с кодом он в
фоне отдаёт OpenCode и может отвечать голосом, пока работает.

Всё личное — в `.env` и `data/workspace/*.md`, а не в коде.

## Быстрый старт

Нужны Linux-сервер с Docker и ключ OpenCode Go.

```bash
git clone https://github.com/maivand-rahmani/matrix.git matrix
cd matrix
./install.sh
```

Обновление, второй компьютер и установка через ИИ-агента:
[`docs/install.md`](docs/install.md). Страница о проекте: [`apps/web/`](apps/web/README.md) — исходники на Blood и статическая сборка в `apps/web/dist`.

For the native terminal workflow, see the [Matrix CLI guide](docs/cli.md).

## Что он умеет

- помнить вас, ставить напоминания, вести список дел, читать веб-страницы;
- читать почту и смотреть календарь, добавлять события (по паролю приложения);
- запускать задачи на сервере через OpenCode и присылать результат;
- говорить и принимать команды на колонке;
- спрашивать подтверждение перед опасными действиями;
- вести долгие цели: планировать, делать шаги, ждать событий и спрашивать вас;
- работать с вашими другими компьютерами (Matrix Nodes);
- использовать разные модели и провайдеров для разных процессов;
- принимать ваши инструкции (`skills/`), расширения, MCP и свои инструменты
  (`PLUGINS_DIR`).

## Документы

- **Matrix 0.2: как устроен автономный агент**: [`docs/matrix2.md`](docs/matrix2.md)
- Управление (цели, модели, лимиты): [`docs/management.md`](docs/management.md)
- Другие компьютеры: [`docs/nodes.md`](docs/nodes.md)
- Расширения и API: [`docs/extensions.md`](docs/extensions.md)
- **Агент: инструменты, безопасность, установка, обновление**:
  [`docs/agent.md`](docs/agent.md)
- Архитектура и карта кода: [`docs/architecture.md`](docs/architecture.md)
- Голосовые команды: [`docs/features.md`](docs/features.md)
- Telegram-бот: [`docs/telegram.md`](docs/telegram.md)
- Голосовой путь Yandex Quasar: [`docs/direct-yandex.md`](docs/direct-yandex.md)

## Структура проекта

```
app.py                       # тонкий launcher для `python3 app.py` (совместимость)
src/matrix_alice/
  __main__.py                # `python3 -m matrix_alice`
  cli.py                     # CLI: setup, runtime, models, nodes, and owner operations
  config.py                  # Settings: env, пути секретов, лимиты, тайминги
  observability.py           # лог и чтение секретов
  bootstrap.py               # composition root: собирает все зависимости
  core/                      # чистая логика без I/O
    dialogue/
      commands.py            # голосовые команды, нормализация, активация
      answers.py             # фиксированные ответы и тексты навыка
      decisions.py           # схема Jev, ack-варианты, route hints
      prompts.py             # build_rules/промпты агента, DEFAULT_SECOND_SSH, DIRECT
      models.py              # PendingConfirmation, AgentOutcome, SpokenReply
    brain/                 # агент: цикл, инструменты, правила подтверждения, промпт
    agent/
      classifier.py          # heuristic_decision — fallback, если Jev недоступен (маршруты main_server/second_server)
      model_policy.py        # выбор модели/thinking под tier задачи
      routing.py             # guard для спекулятивного direct-запроса
      progress.py            # describe_progress(messages, command, second_ssh=...)
    text/
      processing.py          # extract_answer, clean_for_tts, shorten_for_voice, clip/chunk
    memory/
      facts.py               # модель фактов, автопрофиль, формат контекста, сводка
    planning/
      schedule.py            # разбор напоминаний/событий/дат (zoneinfo)
    safety/
      risk.py                # детерминированная политика опасных команд
      security.py            # rate limiter, skill_id, allowlist, forwarding headers
    preferences/
      model.py               # UserPreferences, парсер команд, тихие часы, стиль
  integrations/              # внешние системы
    http/
      pool.py                # общий keep-alive HTTP/HTTPS пул + прогрев
    llm/
      opencode.py            # HTTP-клиент OpenCode, сессии/проекты, выбор модели сессии
      opencode_go.py         # прямой клиент OpenCode Go chat completions
      jev.py                 # Jev + circuit breaker
    storage/
      sqlite.py              # общий SQLite wrapper (WAL, RLock)
      memory_store.py        # memories, transcript + FTS5, summaries
      personal_store.py      # reminders, todos, notes, events, named_sessions
      preferences_store.py   # preferences + timezone
      metrics_store.py       # metrics
      job_store.py           # jobs (retry/stale/retention)
      identity_store.py      # профили и коды привязки Yandex↔Telegram
      audit_store.py         # события аудита
      outbox_store.py        # durable outbox и bridge_state
      telegram_store.py      # чаты, роли, настройки, actions, журнал, алерты
    web/
      fetch.py               # чтение публичных веб-страниц
    yandex/
      quasar.py              # прямой клиент Yandex Station (кэш cookies/CSRF/device)
      login.py               # одноразовый QR-вход для x-token
    telegram/
      client.py              # Telegram Bot API: send/edit/media/commands/webhook
    system/
      health.py              # health-сбор хоста (диск/память/systemd/сертификат)
  services/                  # оркестрация и состояние
    brain/                   # агент, каналы, фоновые задачи, toolbox/
    dialogue/
      conversation.py        # control-команды, Jev, риск, новые команды, /test, /jev
      delivery.py            # TTS/команда в станцию, Telegram-маршрут, retry queue
      state.py               # UserState, UserRegistry, dedupe
    agent/
      agent.py               # запуск задачи OpenCode и разбор ответа
      direct.py              # простые вопросы через OpenCode Go + fallback на агента
      progress.py            # фоновый прогресс-репортер
      monitor.py             # WorkMonitor: статус активных/недавних сессий OpenCode
    memory/
      service.py             # факты, транскрипт, контекст, суммаризация
    personal/
      personal.py            # напоминания, списки, заметки, календарь, сессии
      scheduler.py           # опрос и исполнение напоминаний
      digest.py              # утренняя/вечерняя сводка
    preferences/
      service.py             # настройки пользователя и стиль промпта
    telegram/
      service.py             # TelegramChannel, parse_update, TelegramBridge
      commands.py            # TelegramCommandRouter: команды, кнопки, голос
      responder.py           # доставка TelegramReply (текст/edit/файлы)
      policy.py              # роли, allowlist, rate limit, уведомления
      actions.py             # одноразовые callback-токены
      settings.py            # настройки агента/моделей по чатам/поверхностям
      panels.py              # экраны с кнопками на русском и английском
      texts.py               # тексты бота на двух языках
      voice.py               # STT/TTS адаптеры
      export.py              # экспорт md/json/csv с редакцией
      alerts.py              # алерты, дедуп/recovery/mute
      templates.py           # шаблоны поручений
    notifications/
      service.py             # уведомления: Telegram → голос
    security/
      request_guard.py       # guard webhook и debug-эндпоинтов
      audit.py               # запись/чтение/очистка событий аудита
    identity/
      service.py             # связка профилей Yandex↔Telegram и миграция данных
    maintenance/
      service.py             # ретенция и восстановление stale-задач
    metrics/
      service.py             # запись и агрегация метрик
    watchdog/
      service.py             # health-watchdog с дедупликацией и recovery
    jobs/
      service.py             # журнал фоновых задач и статус
  web/                       # HTTP
    yandex/
      protocol.py            # парсинг Yandex Dialogs и payload ответа
    http/
      handler.py             # HTTP handler + health/stats/test/jev/OPTIONS/HEAD
      server.py              # ThreadingHTTPServer
tests/
  fixtures/prompt_snapshot.json  # эталон промптов/констант
  core/{agent,dialogue,memory,planning,safety,telegram,text}/   # тесты чистой логики
  integrations/{http,llm,storage,telegram,yandex}/             # тесты клиентов/хранилищ
  services/{agent,dialogue,identity,maintenance,memory,jobs,metrics,notifications,personal,preferences,security,telegram,watchdog}/
  web/test_web.py               # HTTP/guard-тесты
  test_config.py                # defaults и env; отдельные config/bootstrap/telegram тесты
compose.yaml                 # запуск в Docker на любой машине
deploy/
  Caddyfile                  # HTTPS reverse proxy (legacy второго сервера)
  caddy.service              # systemd: Caddy (legacy)
  matrix-alice.service       # systemd: webhook (legacy второго сервера)
  matrix-alice.env.example   # пример /etc/matrix-alice.env (legacy)
  opencode-serve.service     # systemd: OpenCode API (legacy)
  docker/                    # Docker-таргет основного сервера (продакшен)
    Dockerfile
    compose.yaml
    .env.example
    .dockerignore
scripts/
  test.sh                    # запустить unit-тесты (stdlib unittest)
  deploy.sh                  # legacy второй сервер: syntax + tests + backup + upload + restart + rollback
  provision_new_server.sh    # основной сервер: одноразовая идемпотентная подготовка
  deploy_new.sh              # основной сервер: Docker-сборка через /srv/bin/svc + smoke
  status.sh                  # здоровье основного сервера (второй сервер опционален)
  logs.sh                    # полезные логи (legacy, all|raw|yandex)
  ask.sh "команда"           # тест без Алисы через /test (legacy)
  backup.sh                  # снимок live-конфигов/сервисов/секретов (legacy)
  jev_probe.py               # проверка Jev (использует общую схему из core)
  oc_probe.py                # отладка OpenCode API
  yandex_login.py            # обёртка над matrix_alice.integrations.yandex.login
docs/
  architecture.md            # слои, зависимости, потоки, хранилище, env, где что менять
  features.md                # голосовые команды и ограничения
  telegram.md                # Telegram-команды, экраны, права, голос, экспорт, алерты
  telegram-improvement-plan.md # план и итоги Telegram-улучшений
  direct-yandex.md           # прямой голосовой путь через Yandex Quasar API
  README.md                  # эксплуатация, API-контракты, история
  troubleshooting.md         # поломки и чеклист
  roadmap.md                 # сделано и дальнейшие планы
  assets/                    # иконка навыка и скрипт генерации
.github/workflows/ci.yml     # CI: compileall, bash -n, unit-тесты (Python 3.12/3.13)
requirements.txt             # requests (рантайм Yandex/QR), опционально qrcode[pil]
pyproject.toml               # описание пакета и консольная команда matrix-alice
AGENTS.md                    # правила для агентов в этом репозитории
.editorconfig                # единый стиль отступов/переводов строк
backups/                     # локальные снимки (в .gitignore, содержат секреты)
live-state/                  # локальные снимки live-состояния (в .gitignore)
```

Подробная карта слоёв, схема SQLite, потоки запросов и полная таблица
переменных окружения — в [`docs/architecture.md`](docs/architecture.md).

## Разработка и тесты

```bash
./scripts/test.sh                      # unit-набор (stdlib unittest, без сети/requests)
PYTHONPATH=src python3 -m matrix_alice --help
PYTHONPATH=src python3 -m matrix_alice stats --days 7
python3 app.py --help                  # совместимый запуск
```

Локально для запуска/CLI Yandex-клиента нужен `requests`:

```bash
python3 -m pip install -r requirements.txt
# опционально для QR-картинки логина:
python3 -m pip install 'qrcode[pil]'
```

Промпты и константы зафиксированы эталоном
`tests/fixtures/prompt_snapshot.json` (тест
`tests/core/dialogue/test_prompt_parity.py`): при намеренном изменении
промптов обновляйте эталон осознанно.

## Деплой

На новой машине хватает корневого `compose.yaml` (см. быстрый старт).
Скрипты `scripts/deploy_new.sh` и `deploy/docker/` — деплой на VPS с
`/srv/bin/svc`, подробности в [`docs/README.md`](docs/README.md).

## Важно

- Не коммить `backups/`, `live-state/`, `.env`, `data/` и `*.sqlite3*`, не
  печатать секреты в логах.
- Подтверждение опасных действий — барьер, а не песочница: OpenCode имеет те
  права, которые вы ему дали.
