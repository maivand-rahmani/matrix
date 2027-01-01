# Архитектура Matrix Alice

Документ описывает, как устроен репозиторий после разделения монолитного
`app.py` на пакет `src/matrix_alice/` с доменными подпакетами и шестью
интегрированными наборами функций (долгая память, Telegram, персональные
данные и планировщик, предпочтения/управление диалогом, безопасность/риск/
эвристики, метрики/деградация). Цель — чтобы новую функцию или правку можно
было внести в одном очевидном месте.

## 1. Принципы

1. **Слои с однонаправленными зависимостями.** `core` — чистая логика без
   I/O и сети; `integrations` — внешние системы (HTTP/LLM, SQLite, Yandex,
   Telegram, system health); `services` — оркестрация и состояние; `web` —
   только HTTP-приём/ответ; `bootstrap` — единственное место сборки.
2. **Доменные подпакеты.** Внутри `core`, `integrations`, `services` код
   разложен по предметным областям (`dialogue`, `agent`, `memory`,
   `personal`, `telegram`, `security`, …), а не плоскими файлами.
3. **Поведение зафиксировано тестами.** Тексты промптов, ответов, команды,
   лимиты и тайминги проверяются unit-тестами; эталон промптов/констант
   лежит в `tests/fixtures/prompt_snapshot.json`.
4. **Конфигурация — один объект.** Все адреса, пути секретов, env-переменные,
   лимиты и тайминги собраны в `config.Settings`. Сервисы получают его явно,
   а не читают глобальные переменные модуля.
5. **Мягкая деградация.** Если SQLite недоступна, сервисы, завязанные на
   неё (память, предпочтения, персональные данные, метрики, jobs,
   планировщик), отключаются, а голосовой путь (Jev/heuristic, direct,
   agent, Yandex/Telegram доставка) продолжает работать.

## 2. Направление зависимостей

```
core/            (чистые константы, модели, парсеры, правила; без I/O/requests/urllib)
  ▲
  │
integrations/    (HTTP-пул, OpenCode/OpenCode Go/Jev, SQLite-хранилища, Yandex Quasar, Telegram, system health)
  ▲
  │
services/        (dialogue, agent, memory, personal, telegram, security, metrics, preferences, watchdog, jobs, notifications)
  ▲
  │
web/             (Yandex Dialogs protocol + ThreadingHTTPServer handler)
  ▲
  │
bootstrap.py     (composition root: Settings + клиенты + сервисы + web)
  ▲
  │
cli.py / __main__.py / app.py
```

- `core` не импортирует `integrations`, `services`, `web`.
- `integrations` не импортирует `services`, `web`.
- `services` не импортирует `web`; входящий запрос приходит как
  `core.dialogue.models.IncomingYandexRequest`.
- `web` вызывает `ConversationService` и возвращает `SpokenReply` в формате
  Yandex Dialogs.
- `bootstrap` знает все слои и создаёт `Application`.
- `app.py` в корне — только совместимый launcher: добавляет `src/` в
  `sys.path` и вызывает `matrix_alice.cli.main`.

## 3. Карта пакета

### `config.py`

`Settings` (frozen dataclass) — единственный источник настроек. Полный
список полей и env-переменных — в разделе 9. В `load_settings()` читаются
только перечисленные там переменные; часть полей (`max_tts`,
`session_ttl`, `progress_*`, `host`/`port` и др.) задаётся только в коде
или через `Settings(...)`/`with_overrides(...)` (CLI `serve --host/--port`).
`opencode_password` / `yandex_x_token` / `opencode_go_api_key` /
`telegram_bot_token` из env имеют приоритет над файлами секретов.

### `observability.py`

- `log(*parts)` — единый формат `[YYYY-MM-DDTHH:MM:SS] [trace=...] ...`
  с `flush=True` (логи смотрят через `sudo -u deploy /srv/bin/svc logs
  matrix-alice` или `scripts/logs.sh`).
- `trace_scope()` / `new_trace_id()` / `get_trace_id()` — короткий
  `trace_id` на HTTP-запрос; он попадает в логи, метрики и аудит.
- Автоматическая редакция секретов в логах (`core/safety/redaction.py`).
- `read_secret(path)` / `read_secret_optional(path)` — чтение файлов секретов.

### `core/`

| Подпакет / модуль | Ответственность |
|---|---|
| `core/dialogue/commands.py` | Словари control-команд (`CONTROL_*`), `ACTIVATION_PREFIXES`, `normalize_command`, `strip_activation`. |
| `core/dialogue/answers.py` | Все фиксированные фразы: помощь, «слушаю», busy, отмена, подтверждение, ошибки, статусы, фразы памяти/настроек/сессий/деталей. |
| `core/dialogue/decisions.py` | Схема вопросов Jev (`JEV_QUESTIONS`: `execution`, `tier`, `risky`, `telegram` и др.), `ROUTE_HINTS`, `ACK_OPTIONS`, `DEFAULT_ACKS`, `pick_ack`, `build_jev_state`, `decision_hint`, `should_answer_directly`. |
| `core/dialogue/models.py` | `AgentOutcome`, `SpokenReply`, `PendingConfirmation`, `IncomingYandexRequest`. |
| `core/dialogue/prompts.py` | `DEFAULT_SECOND_SSH = "root@203.0.113.10"`, `build_rules(second_ssh)`, `build_new_session_prompt`, `build_followup_prompt`, `build_agent_prompt(command, *, fresh_session, second_ssh=DEFAULT_SECOND_SSH, hint=...)`; персона «Матрикс», каналы Яндекс Станция и Telegram, архитектура основного сервера, OpenCode и второй сервер по SSH; `DIRECT_SYSTEM_PROMPT`, `build_direct_messages`. |
| `core/agent/classifier.py` | `heuristic_decision(command)` — лексический Jev-совместимый классификатор для fallback при недоступном Jev; маршруты `main_server` / `second_server` (по умолчанию «сервер» — основной). |
| `core/agent/model_policy.py` | `AgentModel`/`DirectModel`, `decision_tier`, `choose_agent_model`, `choose_direct_model`. |
| `core/agent/routing.py` | `should_speculate_direct(command)` — консервативный guard для спекулятивного прямого вызова (не safety-гейт). |
| `core/agent/progress.py` | `describe_progress(messages, command, second_ssh=DEFAULT_SECOND_SSH)` — короткий статус по активности агента. |
| `core/text/processing.py` | `extract_answer`, `clean_for_tts`, `shorten_for_voice`, `clip_for_dialog`, `chunk_text`. |
| `core/memory/facts.py` | `MemoryFact`/`TranscriptEntry`/`ConversationSummary`, `auto_profile_facts`, `format_context`, `extractive_summary`, лимиты и заголовки контекста. |
| `core/memory/retrieval.py` | Чистый гибридный ретривер: токенизация (ru/en), лексическое совпадение, свежесть, важность, частота использования, сортировка/дедупликация. |
| `core/planning/schedule.py` | `parse_reminder`, `parse_event`, `parse_day_range`, `next_occurrence`, `ParsedReminder`, `DEFAULT_TZ = Europe/Moscow`; вся арифметика по локальному времени через `zoneinfo`. |
| `core/preferences/model.py` | `UserPreferences`, `parse_preference_command`, `is_quiet_now`, `style_instruction`, `describe`. |
| `core/safety/risk.py` | `RiskAssessment`, `DANGEROUS_RULES`, `evaluate_risk(command)` — детерминированная лексическая политика опасных операций. |
| `core/safety/agent_policy.py` | Профиль разрешений OpenCode-сессии: allow-all + deny на секреты (`.env`, `/root/.secrets`, ключи, токены, auth/service-файлы). |
| `core/safety/redaction.py` | Чистая редакция секретов (`redact_text`, `redact_mapping`) для логов/аудита. |
| `core/identity/` | Нормализация каналов/идентичностей, одноразовые 6-значные коды, разбор русских команд привязки. |
| `core/telegram/` | `commands.py` (каталог `CommandSpec`, парсер `/cmd@bot`, `help_text`, `bot_commands`), `callbacks.py` (валидация/сборка inline/reply-клавиатур), `formatting.py` (HTML-escape, разбиение, клип, время), `settings.py` (поверхности, разбор ссылок на модели, цепочка приоритетов), `models.py` (`TelegramContext`, `TelegramReply`, `TelegramAttachment`). |
| `core/safety/security.py` | `RateLimiter`, `check_skill_id`, `parse_allowlist`, `extract_user_ids`, `user_allowed`, `has_forwarding_headers`. |

### `integrations/`

| Подпакет / модуль | Ответственность |
|---|---|
| `integrations/http/pool.py` | `HttpConnectionPool`: потокобезопасный keep-alive пул HTTP/HTTPS (stdlib `http.client`), переиспользование TCP/TLS, `warm()`. |
| `integrations/llm/opencode.py` | `OpenCodeClient`: Basic Auth, `request`, `create_session` (с профилем разрешений), `set_model`, `prompt`, `wait`, `list_messages`, `interrupt`, `delete_session`, `list_sessions`, `list_active_sessions`, `get_session`, `list_projects`, `context_usage`, `compact_session`, `session_inbox`; retry/circuit breaker, `provider_state()`. |
| `integrations/llm/opencode_go.py` | `OpenCodeGoClient`: `POST /openai/v1/chat/completions` к OpenCode Go, Bearer-ключ, `User-Agent: matrix-alice/1.0`, стабильный `x-opencode-session`, выбор модели/`reasoning_effort`, fallback-модель (`direct_fallback_model`), retry/circuit breaker, разбор `choices[0].message.content`. |
| `integrations/llm/resilience.py` | `RetryPolicy`/`retry_call`, `CircuitBreaker`, классификация транзиентных ошибок, фабрики из настроек. |
| `integrations/llm/jev.py` | `JevClient`: запрос к System One, парсинг в dict-решение, circuit breaker на `cooldown_sec`, маркер `_jev_unavailable`, логирование `jev ...`. |
| `integrations/storage/sqlite.py` | `SqliteDatabase`: одно соединение под `RLock`, WAL, `foreign_keys`, `busy_timeout`, `transaction()`. |
| `integrations/storage/memory_store.py` | Таблицы `memories`, `transcript`, `summaries` (миграции колонок, статистика, ретенция, ретривер-поиск), FTS5 `transcript_fts` с триггерами (fallback на `LIKE`). |
| `integrations/storage/personal_store.py` | Таблицы `reminders`, `todos`, `notes`, `events`, `named_sessions`. |
| `integrations/storage/preferences_store.py` | Таблица `preferences` (+ `timezone`, безопасная миграция). |
| `integrations/storage/metrics_store.py` | Таблица `metrics` (запись/выборка/очистка). |
| `integrations/storage/job_store.py` | Таблица `jobs`: попытки, `updated_at`, `session_id`, `kind`, `payload`, восстановление stale/orphan, ретенция. |
| `integrations/storage/identity_store.py` | Таблицы `identities`, `identity_link_codes`: канонический профиль и одноразовые коды. |
| `integrations/storage/audit_store.py` | Таблица `audit_events`:risk/decision/detail/trace_id, фильтры и очистка. |
| `integrations/storage/outbox_store.py` | Таблицы `delivery_outbox` (очередь доставки с backoff/dedupe) и `bridge_state` (offset Telegram). |
| `integrations/storage/telegram_store.py` | Таблицы `telegram_chats`, `channel_settings`, `telegram_actions`, `telegram_command_log`, `telegram_widgets` (не используется), `telegram_templates`, `telegram_export_jobs`, `telegram_processed_updates`, `telegram_alert_state`; миграции профилей, чаты/роли/уведомления, action-токены, дедупликация update, алерты. |
| `integrations/storage/miniapp_run_store.py` | Таблица `miniapp_run_requests`: owner-scoped одноразовые подтверждения запуска (хранится только SHA-256 токена), атомарные `claim`/`invalidate_pending`/`mark_started`/`mark_failed`; неоднозначное состояние `starting` не сбрасывается автоматически. |
| `integrations/yandex/quasar.py` | `YandexQuasar`: x-token → cookies/CSRF → `text_action` / `phrase_action`, кэш сессии (cookies/CSRF/device), `warm()`, fallback CSRF `/iot` ↔ `/quasar`, `chunk_text`. `requests` импортируется лениво. |
| `integrations/yandex/login.py` | Одноразовый QR-вход для x-token (`matrix-alice login` и `scripts/yandex_login.py`). |
| `integrations/telegram/client.py` | `TelegramClient` (Bot API через общий HTTP-пул): `send_message`/`edit_message_text`/`delete_message`/`send_chat_action`, `send_document`/`send_voice` (multipart), `get_file`/`download_file`, `send_rich_message`, `send_message_draft`, `send_checklist`, `set_my_commands`/`get_my_commands`, `set_chat_menu_button`/`get_chat_menu_button`, `get_webhook_info`/`delete_webhook`, `get_me`, `get_updates`; обработка 429 `retry_after`/403/409, токен не логируется. |
| `integrations/system/health.py` | `SystemHealthCollector` (диск, память, load, uptime, `systemctl --failed`, срок TLS-сертификата домена `WATCHDOG_DOMAIN`) и `format_health_line`. |

`integrations/yandex/quasar.py` и `integrations/yandex/login.py` требуют
`requests` только в рантайме: без пакета модули импортируются, `core`-тесты
идут без зависимости, а `YandexQuasar(...)` явно сообщает о нехватке пакета.

### `services/`

| Подпакет / модуль | Ответственность |
|---|---|
| `services/dialogue/conversation.py` | `ConversationService.handle_yandex()` — ping, активация, дубликаты, control-команды, новые команды (статус, jobs, «результат задачи N», работы OpenCode, поправки, «подробнее», память, код привязки/привязать/отвязать/мой профиль, предпочтения/часовой пояс, персональные данные, именованные сессии, сводка, статистика), фоновый флаг, риск-подтверждение + аудит, спекулятивный direct, Jev/heuristic, выбор direct/agent, inline wait, ack, `request timing`, request-метрики с trace_id. Плюс `handle_test()` и `handle_jev()`. |
| `services/dialogue/delivery.py` | `DeliveryService`: `tts()` (дедупликация 10 с), `command()`, `deliver_answer()` (Telegram-only при quiet/prefer_telegram/force_telegram/transport=telegram; длинные ответы → Telegram + краткая выжимка; `last_full_answer`), durable outbox при сбое доставки, `deliver_answer_to_skill()`, `start_retry_worker()`. |
| `services/dialogue/state.py` | `UserState` (сессия OpenCode + `SessionContextManager` compact/rotate, `dialog_mode`, `direct_history`, `pending`, `busy/cancel`, `transport`, флаги фоновой доставки, `current_job_id`), `UserRegistry` + `cleanup_loop`, `ProcessedRequestTracker` (TTL 10 минут). |
| `services/agent/agent.py` | `AgentRunner`: модель по tier → сессия → промпт + `ContextBuilder` → progress → prompt/wait → ответ → memory/metrics/jobs → доставка; отмена и fallback-ошибки. |
| `services/agent/direct.py` | `DirectRunner`: `speculate()` параллельно с Jev, `run()` с готовой спекуляцией или новым вызовом, история прямых вопросов, `ContextBuilder`, fallback на `AgentRunner`, отмена, metrics/jobs. |
| `services/agent/context.py` | `ContextBuilder`: слои style/memory/profile/tasks/reminders/exchange_notes, дедупликация и бюджет `agent_context_budget_chars`. |
| `services/agent/session_context.py` | `SessionContextManager`: проверка `context_usage`, компакция через `compact_session`, проверка inbox, ротация сессии при переполнении (`agent_context_compact_tokens`). |
| `services/agent/monitor.py` | `WorkMonitor`: читает OpenCode-сессии через `/api/session/active`, `/api/session?parentID=null&limit=…&order=desc` и `/api/session/<id>`, скрывает внутренние сессии (`alice:*` и рабочую директорию `matrix-workspace`) и формирует русский статус работ: активные и недавние сессии с состояниями `выполняется`, `завершена`, `прервана`, `ошибка`, `не завершена`. |
| `services/agent/progress.py` | `ProgressReporter.run()`: опрос сообщений раз в `progress_poll`, статус, озвучка в push-режиме раз в `progress_interval`; для фоновых задач и dialog-mode не говорит. |
| `services/memory/service.py` | `MemoryService`: `remember/forget/facts_text`, `observe_user_text`, `record_turn/record_exchange`, query-aware `context_text`, `find_history`, инкрементальная `summarize_if_needed`, ретенция транскрипта, `prune`/`stats`, канонизация user_id. |
| `services/personal/personal.py` | `PersonalService`: разбор и обработка голосовых команд напоминаний, списков дел, заметок, событий календаря, списков/очистки, именованных сессий. |
| `services/personal/scheduler.py` | `SchedulerService`: опрос `due_reminders`, per-user таймзона, bounded executor, retry busy/failed agent-напоминаний с backoff, перепланирование повторяющихся, отключение разовых. |
| `services/personal/digest.py` | `DigestService`: сводка (дела, напоминания на сутки, события на сегодня, health-line) на утро/вечер с per-user таймзоной, до 800 символов. |
| `services/telegram/service.py` | `TelegramChannel` (Bot API или fallback `CommandTelegramSender`), `parse_update` (message/callback), `TelegramBridge` (long polling, структурированный `on_update` + legacy `on_message`, дедупликация update, персистентный offset в SQLite). |
| `services/telegram/commands.py` | `TelegramCommandRouter`: маршрутизация команд, callback-ов, действий; роли/allowlist/rate limit, журнал команд, подтверждения, диалог, голосовые/файловые вложения, `/export`. |
| `services/telegram/responder.py` | `TelegramReplyResponder`: доставка `TelegramReply` — текст/HTML с разбиением, rich HTML, edit/delete, документы, voice, ответы на кнопки, `sendChatAction`. |
| `services/telegram/policy.py` | `TelegramPolicy` и `RateLimiter`: роли owner/admin/user/readonly/blocked, allowlist/режимы доступа, права на команды, per-chat уведомления/тихие часы, rate limit. |
| `services/telegram/actions.py` | `TelegramActionService`: одноразовые callback-токены `act:<token>` с owner/TTL/payload в `telegram_actions` (in-memory fallback). |
| `services/telegram/settings.py` | `TelegramAgentSettingsService`: живые каталоги агентов/моделей OpenCode и direct, валидация, приоритет chat→surface→user→global, применение к сессии с отложенной сменой/ротацией. |
| `services/telegram/panels.py` | `Panels`: экраны с inline-кнопками (главный, колонка, сегодня, дела, напоминания, работа, сервер, память, настройки) на русском и английском. Тексты — в `texts.py`. |
| `services/telegram/views.py` | HTML/текстовые представления статуса, сессий, серверов, задач, памяти; `read_log_tail` с редакцией секретов; `status_icon`/`status_label`. |
| `services/telegram/voice.py` | `TelegramVoiceService`: скачивание голоса с лимитами, STT-адаптеры (OpenAI-совместимый/Yandex), TTS-адаптеры, `/voice`-режимы. |
| `services/telegram/export.py` | `TelegramExportService`: сбор транскрипта/памяти/персональных данных и рендер в Markdown/JSON/CSV с рекурсивной редакцией секретов, очистка временных файлов. |
| `services/telegram/templates.py` | `TemplateService`: встроенные и пользовательские шаблоны поручений (`telegram_templates`). |
| `services/telegram/alerts.py` | `TelegramAlertService`: дедупликация/восстановление алертов, mute, учёт `notify`/тихих часов, watchdog- и runtime-проверки (компоненты, outbox, jobs, сбои компакции), кнопки. |
| `services/identity/service.py` | `LinkService`: коды привязки Yandex↔Telegram, resolve канонического профиля, отвязка, миграция данных при связывании. |
| `services/maintenance/service.py` | `MaintenanceService`: фоновая ретенция метрик/задач/транскрипта/аудита/outbox, восстановление stale jobs. |
| `services/security/audit.py` | `AuditService`: запись/чтение/очистка событий риска, подтверждений и отказов. |
| `services/security/request_guard.py` | `RequestGuard`: проверка skill_id, user allowlist, rate limit по пользователю/IP; `check_debug()` — локальность `/test`, `/jev`, `/stats`. |
| `services/metrics/service.py` | `MetricsService`: запись `answer`-метрик, `summary(days)` с группировкой по path/tier/model (count, errors, avg, p50, p95), `recent`. |
| `services/preferences/service.py` | `PreferenceService`: разбор/сохранение предпочтений, `is_quiet`, `style_instruction`, `prefer_telegram`, `describe`. |
| `services/watchdog/service.py` | `HealthWatchdog`: периодический сбор health, проверка порогов (диск/память/сертификат/failed units), уведомление о новых проблемах и об их устранении, `snapshot()` для сводки. |
| `services/jobs/service.py` | `JobService`: старт/финиш, `active`/`recent`, `format_status`, `format_result` («результат задачи N»), `recover_stale`, `purge_old`, `startup`, `stats`. |
| `services/notifications/service.py` | `NotificationService`: отправка уведомлений сначала в Telegram, затем голосом (`tts`); для `tg:*` голосового fallback нет. |
| `services/miniapp/` | `auth.py` — проверка подписанного Telegram `initData`; `service.py` — owner-only `/app` и `/app/api`; `screens.py` — данные экранов; `tasks.py` — подготовка/подтверждение/статус/отмена задач; `assets.py` — явный allowlist статических JS/CSS и строгий `get_asset()`; `static/` — браузерный ES-модульный фронтенд. |

#### `services/miniapp/static/` — фронтенд Mini App

Фронтенд собран на нативных ES-модулях без сборки и внешних зависимостей;
слои идут сверху вниз, импорты только вниз и внутри своего слайса:

- `app/` — композиционный корень (`create-app.js`), состояние, сессия API,
  тема и `main.js`; только он собирает адаптеры, сервисы, фичи и страницы.
- `pages/` — экраны (`today`, `work`, `agents`, `system`, `settings` и
  legacy-маршруты `plan`, `weather`, `speaker`, `more`, `server`, `memory`),
  получают зависимости явно.
- `widgets/` — переиспользуемые блоки интерфейса (`tab-bar`).
- `features/` — пользовательские сценарии (`agent-run`, `add-entry`,
  `task-actions`, `work-tabs`).
- `shared/` — низкоуровневые API-клиент, i18n, Telegram-мост, UI-компоненты,
  иконки, стили; не знает о верхних слоях.

`index.html` подключает только внешние `/app/assets/app/styles.css` и
`/app/assets/app/main.js`; CSP разрешает скрипты только с `self` и
`https://telegram.org`. Набор отдаваемых файлов перечислен в
`services/miniapp/assets.py`, поэтому произвольные файлы из `static/` не
доступны по HTTP. Направление импортов, циклы, соответствие манифеста файлам
и упаковку контролируют тесты `tests/services/miniapp/test_ui_architecture.py`
и `ui_smoke.mjs`.

### `web/`

| Подмодуль | Ответственность |
|---|---|
| `web/yandex/protocol.py` | `parse_yandex_request()` → `IncomingYandexRequest`; `yandex_response_payload(text, end_session)`; CORS-заголовки. |
| `web/http/handler.py` | `MatrixAliceHandler`: `GET /` и `/health` (детальный health), `/readyz`, `GET /audit` и `/stats` (debug-guard), `HEAD`, `OPTIONS`, `POST /test`/`POST /jev` (debug-guard), `POST /` (guard + аудит отказов + Yandex Dialogs), `GET /app` и `/app/api`, `GET /app/assets/` по allowlist из `services/miniapp/assets.py` (query, traversal, каталоги и не-GET методы отклоняются), trace-scope и редакция логов. |
| `web/http/server.py` | `AliceHTTPServer` (`ThreadingHTTPServer`, `daemon_threads`, `request_queue_size=128`, reuse address), `create_server`, `serve_forever`. |

Эндпоинты:

- `GET /` и `GET /health` — `status` (`ok`/`degraded`), `ready`,
  `components` (storage, memory, metrics, scheduler, telegram, maintenance),
  `providers` (состояние circuit breaker OpenCode/OpenCode Go/direct),
  конфигурационные флаги и `ts`.
- `GET /readyz` — тот же payload; HTTP 503, если `ready=false`.
- `GET /audit?limit=N` — последние события аудита; только локально.
- `GET /stats?days=N` — `{"status":"ok","days":N,"summary":{…}}`; только
  локально (debug-guard).
- `POST /test` — запуск команды без Яндекса (`command`, опционально `user`,
  `dialog`, `decision`, `new_session`); только локально.
- `POST /jev` — посмотреть решение Jev (`command`, `user`); только локально.
- `POST /` — webhook Yandex Dialogs (проходит `RequestGuard`).
- `GET /app` — HTML Mini App (внешний CSS и module-скрипт, CSP); `GET /app/assets/...` — только файлы из allowlist; `POST /app/api` — подписанные owner-only запросы Mini App.
- `HEAD /`, `OPTIONS *` — служебные ответы с CORS.

### `bootstrap.py`

`build_application(settings)` собирает всё в `Application`:

```
Settings
 ├─ read_secret(opencode password / OPENCODE_PASSWORD) + read_secret_optional(jev key)
 │  + OPENCODE_GO_API_KEY или read_secret_optional(go key)
 ├─ HttpConnectionPool (общий для OpenCode, Go, Jev, Telegram)
 ├─ OpenCodeClient, OpenCodeGoClient (settings: retry/breaker/профиль прав), YandexQuasar, JevClient
 ├─ SqliteDatabase + stores (memory, personal, preferences, metrics, jobs,
 │  identity, audit, outbox); при ошибке: degraded mode
 ├─ LinkService, AuditService, PreferenceService, MemoryService (с LLM-суммаризатором),
 │  PersonalService, MetricsService, JobService(recover_on_start=True), SessionContextManager
 ├─ TelegramClient/TelegramChannel (токен из env/файла) → DeliveryService,
 │  NotificationService (Telegram + delivery.tts)
 ├─ UserRegistry(session_context=...), ProcessedRequestTracker, ProgressReporter, ContextBuilder
 ├─ AgentRunner и DirectRunner (fallback_agent=agent), оба с context_builder
 ├─ WorkMonitor (opencode) — статус активных/недавних сессий для «какие идут работы»
 ├─ SystemHealthCollector → HealthWatchdog (notify → notifications.send/telegram_alerts)
 ├─ DigestService (health_provider=watchdog.snapshot, work_monitor/jobs/alerts/identity/preferences)
 ├─ ConversationService (сервисы + identity + audit + jobs + work_monitor)
 ├─ SchedulerService (executor: digest/agent/notify; per-user tz; retry), _ensure_morning_brief()
 ├─ TelegramStore, TelegramPolicy, TelegramActionService, TemplateService,
 │  TelegramAlertService, TelegramAgentSettingsService, TelegramVoiceService,
 │  TelegramExportService, TelegramReplyResponder,
 │  TelegramCommandRouter, TelegramBridge(on_update=router.handle, state_store=outbox)
 ├─ MaintenanceService (telegram_store, stores, outbox, audit)
 └─ RequestGuard, Application
```

`Application.start_background()` поднимает daemon-потоки:

1. `registry.cleanup_loop` — удаление протухших OpenCode-сессий;
2. `_warm` — прогрев HTTP-соединений (OpenCode Go, Jev, OpenCode) и Yandex;
3. `scheduler.start()` — планировщик напоминаний;
4. `watchdog.start()` — health-watchdog;
5. `telegram_bridge.start()` — long polling Telegram (если включён);
7. цикл алертов (`_alert_loop`) и синхронизация меню (`_sync_telegram_menu`);
8. `delivery.start_retry_worker()` — повтор доставок из outbox;
9. `maintenance.start()` — ретенция и восстановление stale-задач.

`Application.stop_background()` останавливает bridge и
остальные фоновые потоки.

`run_server(settings)` собирает приложение, запускает фоновые потоки, пишет
`matrix-alice starting on host:port` и поднимает HTTP-сервер.

### `cli.py` / `__main__.py`

- `python3 -m matrix_alice` / `matrix_alice serve [--host --port]` — webhook;
- `python3 -m matrix_alice yandex devices|command|say` — прямой Quasar;
- `python3 -m matrix_alice login [--out --qr --no-open]` — QR-вход для x-token;
- `python3 -m matrix_alice stats [--days N]` — JSON-сводка метрик из SQLite
  (создаёт/открывает БД по `MATRIX_DB_PATH`, при ошибке печатает JSON с
  `error` и код возврата 1);
- `python3 app.py` — совместимый запуск через корневой launcher.

## 4. Хранилище (SQLite)

Один файл, путь `MATRIX_DB_PATH` (по умолчанию
`/root/.cache/matrix-alice/matrix.sqlite3`; в Docker-таргете —
`/data/matrix.sqlite3`). Режим WAL, одно соединение под `RLock`,
параметризованные запросы, короткие транзакции. Таблицы создаются
`CREATE TABLE IF NOT EXISTS` при инициализации стора.

| Таблица | Назначение / ключевые поля |
|---|---|
| `memories` | Долгие факты и автопрофиль: `user_id, kind, content, created_at, updated_at, importance, expires_at, last_used_at, use_count, source`, уникальность `(user_id, kind, content)`. |
| `transcript` | История реплик: `user_id, role, content, transport, ts`; ретенция по количеству/возрасту. |
| `transcript_fts` | FTS5-индекс по `transcript.content` с триггерами `ai/ad/au`; при сборке SQLite без FTS5 поиск идёт через `LIKE`. |
| `summaries` | Резюме прошлых разговоров: `user_id, content, created_at, from_transcript_id, to_transcript_id, message_count` (инкрементальное покрытие). |
| `reminders` | `user_id, text, action_kind (notify/digest/agent), kind (once/daily/weekly/weekdays), next_run_at, time_of_day, weekdays, enabled, created_at, last_run_at`. Индекс `(enabled, next_run_at)`. |
| `todos` | `user_id, text, done, created_at, done_at`. |
| `notes` | `user_id, text, created_at`. |
| `events` | `user_id, title, start_at, end_at, created_at` (локальный календарь). |
| `named_sessions` | `user_id, name, session_id, created_at`, уникальность `(user_id, name)`; имя нормализуется. |
| `preferences` | `user_id` PK, стили/telegram/тихий режим/тихие часы/`timezone`, `updated_at`. |
| `identities` / `identity_link_codes` | Канонический профиль для Yandex/Telegram и одноразовые коды привязки (TTL). |
| `audit_events` | `ts, user_id, channel, action, risk, decision, detail, summary, trace_id`. |
| `delivery_outbox` / `bridge_state` | Durable-очередь доставки (dedupe, attempts, backoff) и offset Telegram-поллинга. |
| `telegram_chats` | `chat_id PK, chat_type, title, username, user_id, canonical_id, role, notifications_enabled, muted_until, quiet_start, quiet_end, created_at, last_seen_at`. |
| `channel_settings` | Override-настройки по `(scope_type, scope_id, surface, key)` (`chat`/`channel`/`user`, поверхности `yandex_voice`/`telegram_text`/`telegram_voice`), `updated_by/updated_at`. |
| `telegram_actions` | Одноразовые callback-токены: `token, action, payload_json, chat_id, user_id, message_id, expires_at, used_at, one_time`. |
| `telegram_command_log` | Журнал команд/действий (`ts, chat_id, user_id, command, args, result, duration_ms, trace_id`). |
| `telegram_templates` | Пользовательские шаблоны `(user_id, name, text)`. |
| `telegram_export_jobs` | Метаданные экспортов (kind, format, status, file_path, size, timestamps). |
| `telegram_processed_updates` | Дедупликация `update_id` с TTL. |
| `telegram_alert_state` | Состояние алертов: `key, severity, active, message, last_sent_at, muted_until`, служебный `__mute__`. |
| `metrics` | `ts, kind, path, user_id, tier, model, inline, total_ms, jev_ms, answer_ms, ok, detail`; индексы по `ts` и `kind`. |
| `jobs` | `user_id, command, status, background, started_at, finished_at, result, error, attempts, max_attempts, updated_at, session_id, kind, payload`. |

Отдельный файл JSON (не SQLite) — кэш Yandex-сессии
`YANDEX_SESSION_PATH` (`/root/.cache/matrix-alice/yandex-session.json`):
cookies, CSRF, device. Если инициализация SQLite упала, `bootstrap`
логирует `storage init failed` и работает в degraded mode без стора:
память/предпочтения/персоналка/метрики/jobs/планировщик отключены,
`DigestService` отсутствует, команды этих разделов не перехватываются и
уходят в обычный путь, а direct/agent/доставка работают.

## 5. Поток одного голосового запроса

```
Яндекс → Caddy → handler.do_POST()
  → RequestGuard.check_webhook() (skill_id → allowlist → rate limit)
  → parse_yandex_request() → IncomingYandexRequest
  → ConversationService.handle_yandex()
      1. ping (пустая команда + utterance=="ping") → "ok", end_session=true
      2. пустая команда → "Я на связи. Чем могу помочь?"
      3. strip_activation()
      4. duplicate check (session_id:message_id, TTL 10 мин)
      5. help / continue / pull / close / mode / decline / cancel / reset / repeat
      6. новые команды: статус, «что в работе», «какие идут работы» /
         «какие сессии opencode» (WorkMonitor), поправка/уточнение,
         «подробнее», память, предпочтения, персональные данные,
         именованные сессии, сводка, статистика
      7. «в фоне» вырезается из команды
      8. busy → BUSY_NEW_COMMAND_REPLY
      9. подтверждение: pending → command+decision; для новой команды
         pending сбрасывается, затем — спекулятивный direct (если прямой
         путь готов и guard разрешил) параллельно с Jev
      10. JevClient.decide(); если _jev_unavailable → heuristic_decision()
      11. риск: Jev risky >= порога или evaluate_risk() → PendingConfirmation,
          ответ RISKY_CONFIRM_REPLY
      12. выбор пути: should_answer_directly(decision) и готовый direct →
          DirectRunner, иначе AgentRunner
      13. st.busy, JobService.start(), запуск фонового потока
      14. inline wait: для direct в dialog_mode — direct_inline_wait_sec,
          иначе inline_wait_sec (для фоновых задач 0), дедлайн от начала
          запроса; иначе ack pick_ack()/CONFIRM_ACK
  → handler возвращает Yandex Dialogs JSON
```

Фоновый поток `DirectRunner.run()`:

- `choose_direct_model(decision)`: quick/standard → `opencode_go_model` +
  `direct_reasoning_effort`; deep → `direct_deep_model` +
  `direct_deep_reasoning_effort`.
- Использует `speculation`, если ключ модели совпал (и не было сброса
  истории); иначе строит сообщения из истории и `build_direct_messages`.
- К системному промпту добавляются style-instruction предпочтений и
  memory-контекст.
- `OpenCodeGoClient.chat(messages, session_id="alice-<user>", model,
  reasoning_effort)` → `clean_for_tts` → `record_direct_exchange` →
  job finish, metrics `answer` (path=direct), memory `record_exchange`
  (в фоне `summarize_if_needed`) → `DeliveryService.deliver_answer`.
- При ошибке/пустом ответе: metric `fallback`, делегирование в
  `AgentRunner.run` в том же потоке (busy остаётся за агентом).

Фоновый поток `AgentRunner.run()`:

- `choose_agent_model(decision)`: quick/standard/deep → модель и variant
  (`low/high/max`), provider `agent_model_provider` (пусто — default
  OpenCode); при смене tier у существующей сессии вызывается `set_model`.
- `UserState.session(force_new, model)`: сессия живёт `session_ttl` (1 час),
  создаётся с `opencode_dir`; при `force_new`/истечении старая удаляется.
- `build_agent_prompt(command, fresh_session, second_ssh, hint=decision_hint)`
  + style-instruction предпочтений + memory-контекст.
- `ProgressReporter.run()` опрашивает сообщения раз в `progress_poll` (15 с),
  описывает статус, в push-режиме (и не для фоновых) озвучивает раз в
  `progress_interval` (60 с), защита от зависания — `PROGRESS_STALLED_REPLY`.
- `OpenCodeClient.prompt()` + `wait()` (таймаут `agent_timeout` = 900 с) →
  `list_messages` → `extract_answer` → `clean_for_tts`; при отсутствии
  ответа сессия удаляется и возвращается `AGENT_NO_ANSWER_REPLY`.
- job finish, metrics `answer` (path=agent), memory `record_exchange` +
  summarize → `DeliveryService.deliver_answer`.

Отмена: `CONTROL_CANCEL` ставит `st.cancel`, вызывает `interrupt()` и
`deliver`/runner завершает задачу с job `cancelled` и metric `ok=false,
detail=cancelled`.

## 6. Риск, Jev и эвристический fallback

- **Jev** (`integrations/llm/jev.py`): если `JEV_ENABLED=false`, или сработал
  circuit breaker (`jev_cooldown_sec` = 60 с после ошибки), или запрос не
  удался — возвращается `{"_jev_unavailable": True}`. Тогда
  `ConversationService` вызывает `heuristic_decision(command)` из
  `core/agent/classifier.py` (лексические правила: smalltalk, серверы,
  web, действия, вопросы → intent/route/execution/tier/ack) и логирует
  `jev unavailable, using heuristic decision`.
- **Прямой путь** включается только при `execution=direct`, `route=none`,
  не control, `risky < JEV_RISKY_THRESHOLD`, `telegram < 0.7`
  (`should_answer_directly`) и наличии ключа/клиента OpenCode Go.
  `DIRECT_ENABLED=false` отключает его полностью.
- **Риск-политика** (`core/safety/risk.py`) — лексические правила по
  русским и английским фразам (удаление файлов/данных/сервисов, reboot/
  shutdown, systemctl stop/restart/disable/mask, docker rm/prune/down,
  drop/truncate, перезапись, chmod/chown -R, отключение firewall) с
  benign-исключениями для «напомин…», «заметк…», «список дел», «задач…».
  Срабатывает при `RISK_POLICY_ENABLED=true`. Подтверждение также
  требуется при `risky >= JEV_RISKY_THRESHOLD` (0.85) и
  `JEV_CONFIRM_RISKY=true`. Подтверждённая команда всегда идёт в агента
  (не в direct).
- **Спекуляция** (`should_speculate_direct`): пропускает короткие
  (≤500 символов) реплики без технических/инфраструктурных слов и
  action-основ; результат спекуляции используется только если Jev выбрал
  direct с тем же tier/моделью и не было risky-подтверждения/сброса
  истории.

## 7. Доставка ответов и Telegram

`DeliveryService.deliver_answer(st, answer, inline_claimed)`:

1. Определяет `prefer_telegram` и `quiet` из `PreferenceService`
   (`is_quiet` учитывает `USER_TIMEZONE` и интервал, в т.ч. через полночь).
2. Если Telegram доступен и (`transport == "telegram"` или
   `force_telegram` (фоновая задача) или `prefer_telegram` или `quiet`) —
   ответ уходит **только в Telegram** (`_deliver_telegram_only`): ждёт
   короткое окно inline-claim (0.2 с), отправляет; при неудаче — fallback
   на Yandex-доставку (или в очередь, если Yandex недоступен).
   `st.last_answer`/`answer_ready` всё равно заполняются.
3. Иначе, если Telegram доступен и длина ответа больше
   `telegram_long_answer_threshold` (900): полный текст отправляется в
   Telegram; при успехе сохраняется `st.last_full_answer` и голосовая
   версия сокращается `shorten_for_voice(answer, max_chars=400)`; при
   неудаче голос получает полный ответ.
4. `st.last_answer = answer`, `st.answer_ready = True`,
   `st.last_progress = ""`.
5. В `dialog_mode`: поток `deliver_answer_to_skill()` ждёт
   `answer_trigger_delay` (1 с), проверяет `inline_claimed`, шлёт команду
   `ANSWER_COMMAND` через Quasar `text_action`; при ошибке команды —
   fallback `tts(answer)`, затем Telegram, затем очередь.
   В push-режиме: `tts(answer)` (если inline не забрал ответ), при ошибке —
   Telegram-fallback, затем очередь.
6. `_failed`-очередь: `retry_failed()` раз в 30 с пробует Telegram, затем
   Yandex TTS; `start_retry_worker()` запускается в `start_background`.
7. Настройка «подробнее»: `ConversationService._details_reply()` берёт
   `st.last_full_answer` и отправляет его через `NotificationService`
   (Telegram, иначе голос); ответ пользователю — «Отправил подробности в
   Telegram.» / «Не удалось отправить подробности.» / «Подробностей нет.»

`TelegramChannel`:

- Токен: `TELEGRAM_BOT_TOKEN` или файл `TELEGRAM_BOT_TOKEN_PATH`; chat id:
  `TELEGRAM_CHAT_ID` или файл `TELEGRAM_CHAT_ID_PATH`.
- `send(user_id, text, ...)`: если user_id вида `tg:<chat>` — отправка в
  этот чат, иначе в `TELEGRAM_CHAT_ID`; Bot API через `TelegramClient`
  (длинные сообщения режутся `split_message` по 4096 символов). При
  наличии Bot API-клиента и chat id используется только Bot API: после
  попытки ошибки fallback не делается (чтобы не задублировать сообщение).
  Если Bot API недоступен (нет токена/chat id), используется
  `CommandTelegramSender` с `TELEGRAM_SEND_COMMAND` (по умолчанию
  `sudo -n -u matrix /usr/local/bin/matrix-telegram-send`).
- `TelegramBridge`: включается при `TELEGRAM_BRIDGE_ENABLED=true` и
  наличии клиента с токеном. Long polling `getUpdates` с
  `TELEGRAM_POLL_TIMEOUT` (25 с), `allowed_updates = message,
  callback_query`, ошибка опроса → лог и
  пауза 2 с; offset сохраняется в `bridge_state` (`TELEGRAM_OFFSET_PERSIST`),
  update дедуплицируются через `telegram_processed_updates`. Allowlist
  чатов — `TELEGRAM_ALLOWED_CHAT_IDS`.
- Структурированный путь update: `parse_update()` → `TelegramContext` →
  `TelegramCommandRouter.handle(ctx)` → `TelegramReply` →
  `TelegramReplyResponder.send()`. Роутер проверяет роль/allowlist/rate
  limit (`from.id`), ведёт журнал команд, обрабатывает слэш-команды,
  callback-и (`cmd:`, `act:<token>`, `dlg:`, `p:`, `spk:`, `set:`, `status:`,
  `alerts:` и др.), голосовые/фото/документы и передаёт
  обычный текст в `bootstrap.telegram_on_message()` →
  `ConversationService.handle_yandex()` (user_id `tg:<chat_id>`, transport
  `telegram`, `session_id="tg-<chat_id>"`). Для риск-подтверждений
  используются одноразовые action-токены «Подтвердить»/«Отмена»; под
  ответом — «Подробнее/Повторить/Стоп».
- Прочее: `TelegramAgentSettingsService` (живые каталоги OpenCode,
  поверхность/чат/пользователь/глобально, отложенное применение),
  `TelegramVoiceService` (STT/TTS), `TelegramExportService`
  (redacted md/json/csv), `TemplateService`, `TelegramAlertService`
  (дедуп/recovery/mute/runtime/watchdog). Подробное руководство —
  [`telegram.md`](telegram.md).
- `NotificationService.send()`: сначала Telegram (если доступен), затем
  голос `delivery.tts`; для `tg:*` голосового fallback нет.

## 8. Память, персональные данные, планировщик, watchdog

### Память

- `record_exchange(user, user_text, assistant_text, transport)`: пишет две
  реплики в `transcript`, при `MEMORY_AUTO_PROFILE=true` добавляет
  найденные профильные факты (`auto_profile_facts`), затем в фоне
  `summarize_if_needed`.
- `context_text(user, query)`: факты до `MEMORY_CONTEXT_LIMIT` (6),
  последние 2 сводки, до 2 совпадений из транскрипта по запросу —
  форматируется `core.memory.format_context` и добавляется к промпту
  direct/agent.
- `summarize_if_needed`: при `MEMORY_SUMMARY_ENABLED` и количестве записей
  транскрипта >= `MEMORY_SUMMARY_EVERY` (8) и >= порога следующей сводки,
  берёт последние `max(every*2, 12)` записей, вызывает суммаризатор
  (в `bootstrap` — `opencode_go.chat(...)` с системным промптом на русском,
  `session_id="alice-summary"`, `reasoning_effort="low"`, модель
  `opencode_go_model`) или `extractive_summary` при ошибке/отсутствии;
  результат режется до 1000 символов и пишется в `summaries`.
- `find_history` — поиск по транскрипту (FTS5 или LIKE), лимит
  `MEMORY_HISTORY_LIMIT` (8); голосом показываются до 3 совпадений.

### Персональные данные и планировщик

- `PersonalService.handle()` обрабатывает команды календаря, напоминаний,
  списков дел и заметок; `parse_reminder`/`parse_event`/`parse_day_range`
  в `core/planning/schedule.py` не делают I/O и принимают `now` и
  `tz_name` явно.
- `kind` напоминания: `once`, `daily`, `weekly`, `weekdays`;
  `action_kind`: `notify`, `digest`, `agent` (по тексту).
- `SchedulerService.tick()`: выбирает `due_reminders(now)`, вызывает
  executor (`bootstrap._scheduled_executor`): digest → `DigestService.build`
  и `NotificationService.send`; agent → запускает
  `conversation.handle_yandex()` с `session_id="scheduled-<id>"` (для
  `tg:*` ставит transport telegram; при `BUSY_NEW_COMMAND_REPLY` шлёт
  уведомление «Не смог выполнить задачу по расписанию: ассистент был
  занят.»); notify → `NotificationService.send`. Затем повторяющиеся
  пересчитываются `next_occurrence`, разовые отключаются (`enabled=0`,
  `last_run_at=now`).
- `_ensure_morning_brief(settings, personal_store)`: при заданных
  `MORNING_BRIEF_TIME` и `MORNING_BRIEF_USER` создаёт (если ещё нет
  digest-напоминания со словом «утренн…») ежедневное напоминание
  «каждое утро в HH:MM утренняя сводка».

### Watchdog

- `SystemHealthCollector.collect()`: `disk_percent`, `mem_percent`,
  `load_1m`, `uptime_sec`, `failed_units`, `cert_days_left`, `checked_at`;
  каждая проверка изолирована (ошибка → `None`).
- `HealthWatchdog.check_once()`: пороги `DISK_WARN_PERCENT` (85),
  `MEM_WARN_PERCENT` (90), `CERT_WARN_DAYS` (14) и `failed_units > 0`;
  уведомляет только о новых проблемах и об исчезновении старых
  («Проблема устранена: …»), дедупликация по ключам `disk/mem/cert/
  failed_units`. Нотификация идёт через `notifications.send(
  settings.morning_brief_user or "", text)` → Telegram (общий chat id) или
  голос. `snapshot()` отдаёт строку для сводки.

## 9. Безопасность

`RequestGuard` (`services/security/request_guard.py`) применяется к
`POST /` (webhook). Порядок проверок:

1. **skill_id** (`WEBHOOK_VERIFY_SKILL_ID=true`): `session.skill_id` (или
   `payload.skill_id`) должен совпасть с `WEBHOOK_SKILL_ID`; иначе
   `403 {"error":"forbidden skill"}`. Пустой `WEBHOOK_SKILL_ID` отключает
   проверку (`check_skill_id` возвращает True).
2. **User allowlist** (`WEBHOOK_USER_ALLOWLIST`, через запятую/пробел):
   если не пуст, хотя бы один `user_id` из `session.user.user_id`,
   `session.user_id`, `payload.user_id` должен быть в списке; иначе
   `403 {"error":"forbidden user"}`.
3. **Rate limit**: token bucket на ключ (user_id из payload, иначе
   `client_ip`, иначе `anonymous`); `WEBHOOK_RATE_LIMIT_PER_MIN` (60) и
   `WEBHOOK_RATE_LIMIT_BURST` (20); при превышении — `429 {"error":"rate
   limit exceeded"}`. Неположительные значения настроек — fail closed.

**Отладочные эндпоинты** `/test`, `/jev`, `/stats` проходят
`check_debug()`: при `DEBUG_ENDPOINTS_ALLOW_REMOTE=false` (по умолчанию)
запрос отклоняется `403 {"error":"debug endpoints are local only"}`, если
в заголовках есть непустой `X-Forwarded-For` или `Forwarded`. Это значит,
что через Caddy (он добавляет `X-Forwarded-For`) отладка недоступна;
локальный `curl http://100.64.0.10:8080/...` с основного сервера (или
`127.0.0.1:8080` внутри контейнера) работает.
`GET /` (health) не защищён guard'ом и не содержит секретов.

**Риск-политика** и подтверждение описаны в разделе 6. **Секреты** читаются
из `/root/.secrets/*` (или env-переменных) и не логируются; `TelegramClient`
маскирует токен в сообщениях об ошибках.

## 10. Где что менять

| Задача | Файл(ы) |
|---|---|
| Изменить поведение/текст промпта агента | `src/matrix_alice/core/dialogue/prompts.py`; эталон — `tests/fixtures/prompt_snapshot.json`, тест — `tests/core/dialogue/test_prompt_parity.py` (обновлять эталон только при намеренном изменении) |
| Изменить промпт простых вопросов | `src/matrix_alice/core/dialogue/prompts.py` (`DIRECT_SYSTEM_PROMPT`, `build_direct_messages`) |
| Изменить правила выбора direct/agent | `src/matrix_alice/core/dialogue/decisions.py`, при Jev-фолбэке — `src/matrix_alice/core/agent/classifier.py` |
| Изменить модели/мышление под задачу | `src/matrix_alice/core/agent/model_policy.py`, `src/matrix_alice/config.py` (`direct_*`, `agent_model_*`, `agent_variant_*`) |
| Изменить модель/endpoint/ключ OpenCode Go | `src/matrix_alice/config.py`, `src/matrix_alice/integrations/llm/opencode_go.py`; ключ в `.env` контейнера (`OPENCODE_GO_API_KEY`) или `/root/.secrets/opencode-go-api-key` |
| Изменить keep-alive пул/прогрев | `src/matrix_alice/integrations/http/pool.py`, `src/matrix_alice/bootstrap.py` (`_warm`) |
| Добавить голосовую команду | `src/matrix_alice/core/dialogue/commands.py` + ветка в `src/matrix_alice/services/dialogue/conversation.py` + текст в `src/matrix_alice/core/dialogue/answers.py` |
| Поменять ack-фразы или схему вопросов Jev | `src/matrix_alice/core/dialogue/decisions.py` (и при необходимости эталон/тест промптов) |
| Изменить маршрутизацию/подсказки Jev | `src/matrix_alice/core/dialogue/decisions.py` (`ROUTE_HINTS`, `decision_hint`) |
| Изменить прогресс-фразы | `src/matrix_alice/core/agent/progress.py` (`describe_progress(..., second_ssh=...)`; + `src/matrix_alice/core/dialogue/answers.py` для stalled) |
| Изменить статус работ OpenCode («какие идут работы») | `src/matrix_alice/services/agent/monitor.py`, `src/matrix_alice/services/dialogue/conversation.py` (`_WORK_STATUS_COMMANDS`/`_WORK_STATUS_RE`), `src/matrix_alice/integrations/llm/opencode.py` |
| Изменить лимиты/тайминги/env | `src/matrix_alice/config.py` (и `tests/test_config.py`) |
| Изменить вызовы OpenCode API | `src/matrix_alice/integrations/llm/opencode.py` |
| Изменить прямой вызов модели | `src/matrix_alice/integrations/llm/opencode_go.py`, `src/matrix_alice/services/agent/direct.py` |
| Изменить Jev-клиент/фолбэк | `src/matrix_alice/integrations/llm/jev.py`, `src/matrix_alice/core/agent/classifier.py` |
| Изменить работу со станцией/Yandex | `src/matrix_alice/integrations/yandex/quasar.py`, `src/matrix_alice/integrations/yandex/login.py` |
| Изменить доставку/дедупликацию/Telegram-маршрут | `src/matrix_alice/services/dialogue/delivery.py`, `src/matrix_alice/services/notifications/service.py`, `src/matrix_alice/services/telegram/service.py` |
| Изменить Telegram Bot API клиент | `src/matrix_alice/integrations/telegram/client.py` |
| Изменить Telegram-команды/кнопки/доступ | `src/matrix_alice/services/telegram/commands.py`, `src/matrix_alice/services/telegram/policy.py`, `src/matrix_alice/core/telegram/commands.py` |
| Изменить экраны Telegram | `src/matrix_alice/services/telegram/panels.py`, `src/matrix_alice/services/telegram/texts.py` |
| Изменить настройки агента/модели в Telegram | `src/matrix_alice/services/telegram/settings.py`, `src/matrix_alice/core/telegram/settings.py` |
| Изменить голос/экспорт/алерты/шаблоны Telegram | `src/matrix_alice/services/telegram/{voice,export,alerts,templates}.py` |
| Изменить Telegram-хранилище | `src/matrix_alice/integrations/storage/telegram_store.py` |
| Изменить жизненный цикл сессий/cleanup | `src/matrix_alice/services/dialogue/state.py` |
| Изменить память/суммаризацию | `src/matrix_alice/core/memory/facts.py`, `src/matrix_alice/services/memory/service.py`, `src/matrix_alice/integrations/storage/memory_store.py` |
| Изменить предпочтения/тихие часы/стиль | `src/matrix_alice/core/preferences/model.py`, `src/matrix_alice/services/preferences/service.py`, `src/matrix_alice/integrations/storage/preferences_store.py` |
| Изменить напоминания/календарь/списки/заметки | `src/matrix_alice/core/planning/schedule.py`, `src/matrix_alice/services/personal/personal.py`, `src/matrix_alice/integrations/storage/personal_store.py` |
| Изменить планировщик/утренний бриф/сводку | `src/matrix_alice/services/personal/scheduler.py`, `src/matrix_alice/services/personal/digest.py`, `src/matrix_alice/bootstrap.py` |
| Изменить риск-политику/подтверждение | `src/matrix_alice/core/safety/risk.py`, `src/matrix_alice/services/dialogue/conversation.py` |
| Изменить защиту webhook/лимиты/debug-guard | `src/matrix_alice/core/safety/security.py`, `src/matrix_alice/services/security/request_guard.py`, `src/matrix_alice/web/http/handler.py` |
| Изменить метрики/статистику | `src/matrix_alice/services/metrics/service.py`, `src/matrix_alice/integrations/storage/metrics_store.py`, `src/matrix_alice/cli.py`, `src/matrix_alice/web/http/handler.py` |
| Изменить jobs/фон/поправки | `src/matrix_alice/services/jobs/service.py`, `src/matrix_alice/integrations/storage/job_store.py`, `src/matrix_alice/services/dialogue/conversation.py`, `src/matrix_alice/services/dialogue/state.py` |
| Изменить watchdog/health-сбор | `src/matrix_alice/services/watchdog/service.py`, `src/matrix_alice/integrations/system/health.py` |
| Изменить HTTP-эндпоинты/health | `src/matrix_alice/web/http/handler.py`, `src/matrix_alice/web/yandex/protocol.py` |
| Добавить новую интеграцию/сервис | создать модуль в соответствующем подпакете `integrations/` или `services/`, подключить в `src/matrix_alice/bootstrap.py` |
| Добавить CLI-команду | `src/matrix_alice/cli.py` |
| Обновить тесты | зеркальный путь в `tests/` (`tests/core/…`, `tests/integrations/…`, `tests/services/…`, `tests/web/…`) |

## 11. Конфигурация и секреты

Все переменные читаются в `config.load_settings()`. Значения по умолчанию
приведены из `config.py`; в продакшене на основном сервере они
переопределяются в `/srv/services/matrix-alice/.env` (пример —
`deploy/docker/.env.example`): `OPENCODE_BASE_URL=http://100.64.0.10:4096`,
`OPENCODE_DIR=/home/developer/matrix-workspace`, `OPENCODE_PASSWORD`
(пароль из `/root/.secrets/matrix-opencode-password`),
`YANDEX_SESSION_PATH=/data/yandex-session.json`,
`MATRIX_DB_PATH=/data/matrix.sqlite3`, `WATCHDOG_DOMAIN=matrix.example.com`.

### OpenCode (агент)

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `OPENCODE_BASE_URL` | `http://100.64.0.10:65535` (legacy; в продакшене `http://100.64.0.10:4096`) | HTTP API OpenCode |
| `OPENCODE_USER` | `opencode` | Basic Auth пользователь |
| `OPENCODE_DIR` | `/home/deploy/server` (legacy; в продакшене `/home/developer/matrix-workspace`) | рабочая директория сессий агента |
| `OPENCODE_PASSWORD_PATH` | `/root/.secrets/opencode-deploy-password` | файл пароля OpenCode (в продакшене используется `OPENCODE_PASSWORD` / `/root/.secrets/matrix-opencode-password`) |
| `OPENCODE_PASSWORD` | — (пусто) | явный пароль, приоритетнее файла |
| `AGENT_TIMEOUT` | `900` | таймаут ожидания агента, сек |
| `SECOND_SERVER_SSH` | `root@203.0.113.10` | SSH-цель второго сервера в промпте и прогрессе |

### OpenCode Go (прямой путь) и модели агента

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `OPENCODE_GO_BASE_URL` | `https://opencode.ai/inference/go` | base URL OpenCode Go |
| `OPENCODE_GO_MODEL` | `deepseek-v4.1-flash-fast` | модель простых/стандартных прямых вопросов |
| `OPENCODE_GO_API_KEY_PATH` | `/root/.secrets/opencode-go-api-key` | файл ключа OpenCode Go |
| `OPENCODE_GO_API_KEY` | — (пусто) | явный ключ, приоритетнее файла |
| `OPENCODE_GO_TIMEOUT` | `30.0` | таймаут прямого запроса, сек |
| `DIRECT_ENABLED` | `true` | включён ли прямой путь |
| `DIRECT_MAX_TOKENS` | `600` | лимит токенов ответа |
| `DIRECT_HISTORY_MESSAGES` | `12` | сколько сообщений истории держать |
| `DIRECT_DEEP_MODEL` | `deepseek-v4.1-flash` | модель глубоких прямых вопросов |
| `DIRECT_REASONING_EFFORT` | `low` | thinking обычных прямых вопросов |
| `DIRECT_DEEP_REASONING_EFFORT` | `high` | thinking глубоких прямых вопросов |
| `DIRECT_INLINE_WAIT_SEC` | `3.5` | дедлайн inline-ответа прямого пути, сек |
| `DIRECT_FALLBACK_MODEL` | — (пусто) | fallback-модель прямого пути при сбое основной |
| `OPENCODE_AGENT_PROVIDER` | `opencode-go` | provider моделей агента (пусто — default OpenCode) |
| `OPENCODE_AGENT_MODEL_QUICK` | `deepseek-v4.1-flash-fast` | модель агента для tier=quick |
| `OPENCODE_AGENT_MODEL_STANDARD` | `deepseek-v4.1-flash-fast` | модель агента для tier=standard |
| `OPENCODE_AGENT_MODEL_DEEP` | `deepseek-v4.1-flash-fast` | модель агента для tier=deep |
| `OPENCODE_AGENT_VARIANT_QUICK` | `low` | thinking-вариант quick |
| `OPENCODE_AGENT_VARIANT_STANDARD` | `high` | thinking-вариант standard |
| `OPENCODE_AGENT_VARIANT_DEEP` | `max` | thinking-вариант deep |

### Контекст агента, устойчивость LLM, доставка и надёжность

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `AGENT_CONTEXT_BUDGET_CHARS` | `8000` | бюджет общего контекста агента/direct, символов |
| `AGENT_CONTEXT_COMPACT_TOKENS` | `150000` | порог контекста OpenCode-сессии для компакции/ротации |
| `AGENT_CONTEXT_COMPACT_DELIVERY` | `steer` | режим доставки запроса компакции |
| `AGENT_CONTEXT_COMPACT_MAX_RETRIES` | `2` | повторы запроса компакции |
| `AGENT_CONTEXT_COMPACT_RETRY_DELAY_SEC` | `0.2` | пауза между повторами компакции, сек |
| `AGENT_CONTEXT_MAX_COMPACTIONS` | `2` | сколько компакций пробовать до ротации сессии |
| `LLM_RETRY_ATTEMPTS` | `3` | число попыток транзиентных сбоев LLM |
| `LLM_RETRY_BACKOFF_SECONDS` | `0.5` | начальная пауза retry, сек |
| `LLM_RETRY_MAX_BACKOFF_SECONDS` | `2.0` | максимальная пауза retry, сек |
| `LLM_RETRY_JITTER` | `0.0` | доля джиттера задержки retry |
| `LLM_CIRCUIT_FAILURE_THRESHOLD` | `5` | ошибок до размыкания circuit breaker |
| `LLM_CIRCUIT_RECOVERY_SECONDS` | `30.0` | пауза до полуоткрытия breaker, сек |
| `MEMORY_RETRIEVAL_ENABLED` | `true` | включён гибридный ретривер памяти |
| `MEMORY_TRANSCRIPT_MAX_MESSAGES` | `1000` | лимит записей транскрипта на пользователя |
| `MEMORY_TRANSCRIPT_MAX_AGE_DAYS` | `180` | максимальный возраст записей транскрипта, дней |
| `MEMORY_RELEVANCE_DECAY_DAYS` | `30.0` | период затухания свежести при ранжировании, дней |
| `MEMORY_CONTEXT_CHARS` | `1200` | бюджет контекста памяти в промпте, символов |
| `IDENTITY_ENABLED` | `true` | включено связывание профилей Yandex↔Telegram |
| `IDENTITY_LINK_TTL_SECONDS` | `600` | срок действия кода привязки, сек |
| `DELIVERY_OUTBOX_ENABLED` | `true` | включена durable-очередь доставки |
| `DELIVERY_OUTBOX_MAX_ATTEMPTS` | `5` | максимум попыток доставки из outbox |
| `DELIVERY_OUTBOX_BACKOFF_SECONDS` | `2.0` | начальный backoff outbox, сек |
| `DELIVERY_OUTBOX_MAX_BACKOFF_SECONDS` | `300.0` | максимальный backoff outbox, сек |
| `DELIVERY_RETRY_INTERVAL` | `30.0` | период фонового retry worker доставки, сек |
| `TELEGRAM_OFFSET_PERSIST` | `true` | сохранять offset Telegram-поллинга в SQLite |
| `JOBS_RETENTION_DAYS` | `30` | ретенция журнала jobs, дней |
| `JOB_MAX_ATTEMPTS` | `3` | максимум попыток фоновой задачи |
| `JOB_STALE_SECONDS` | `3600` | возраст задачи для признания stale, сек |
| `SCHEDULER_RETRY_ATTEMPTS` | `3` | повторы занятых/упавших agent-напоминаний |
| `SCHEDULER_RETRY_BACKOFF_SECONDS` | `60.0` | начальный backoff retry напоминания, сек |
| `SCHEDULER_RETRY_MAX_BACKOFF_SECONDS` | `3600.0` | максимальный backoff retry напоминания, сек |
| `SCHEDULER_MAX_WORKERS` | `4` | размер ограниченного пула планировщика |
| `SCHEDULER_ASYNC_DISPATCH` | `false` | выполнять действия напоминаний асинхронно |
| `AGENT_PERMISSION_PROFILE_ENABLED` | `true` | передавать OpenCode профиль прав с deny секретов |
| `AUDIT_ENABLED` | `true` | записывать события аудита риска/подтверждений |
| `AUDIT_RETENTION_DAYS` | `90` | ретенция аудита, дней |
| `LOG_REDACTION_ENABLED` | `true` | редактировать секреты в логах |
| `MAINTENANCE_ENABLED` | `true` | включён фоновый maintenance |
| `MAINTENANCE_INTERVAL` | `3600` | период maintenance, сек |
| `METRICS_RETENTION_DAYS` | `30` | ретенция метрик, дней |
| `TRACE_ID_ENABLED` | `true` | добавлять `trace_id` в логи/аудит/метрики |

### Yandex и Jev

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `YANDEX_STATION_DEVICE_ID` | `YOUR_STATION_ID` | platform_id станции |
| `YANDEX_X_TOKEN_PATH` | `/root/.secrets/yandex-x-token` | файл x-token |
| `YANDEX_SESSION_PATH` | `/root/.cache/matrix-alice/yandex-session.json` | кэш cookies/CSRF/device |
| `YANDEX_X_TOKEN` | — (пусто) | явный x-token, приоритетнее файла |
| `JEV_URL` | `https://opencode.ai/zen/v1/systemone` | endpoint Jev |
| `JEV_MODEL` | `jev-1.13-free` | модель Jev |
| `JEV_TIMEOUT` | `1.5` | таймаут Jev, сек |
| `JEV_ENABLED` | `true` | включён ли Jev (иначе всегда heuristic) |
| `JEV_CONFIRM_RISKY` | `true` | спрашивать подтверждение при risky от Jev |
| `JEV_RISKY_THRESHOLD` | `0.85` | порог risky |
| `JEV_SEND_CONTEXT` | `true` | отправлять контекст диалога в Jev |
| `JEV_API_KEY_PATH` | `/root/.secrets/jev-api-key` | файл ключа Jev (опционально) |
| `ANSWER_COMMAND` | `скажи ии агенту ответ` | триггер возврата в навык за ответом |

### Память, Telegram, персональные данные, предпочтения

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `MATRIX_DB_PATH` | `/root/.cache/matrix-alice/matrix.sqlite3` | файл SQLite |
| `MEMORY_ENABLED` | `true` | включена ли долгая память |
| `MEMORY_CONTEXT_LIMIT` | `6` | максимум фактов/сводок в контексте промпта |
| `MEMORY_HISTORY_LIMIT` | `8` | лимит поиска по транскрипту |
| `MEMORY_SUMMARY_ENABLED` | `true` | включена ли суммаризация |
| `MEMORY_SUMMARY_EVERY` | `8` | записей транскрипта на сводку |
| `MEMORY_AUTO_PROFILE` | `true` | автоизвлечение профильных фактов |
| `TELEGRAM_BOT_TOKEN_PATH` | `/root/.secrets/telegram-bot-token` | файл токена бота |
| `TELEGRAM_BOT_TOKEN` | — (пусто) | явный токен, приоритетнее файла |
| `TELEGRAM_CHAT_ID_PATH` | `/root/.secrets/telegram-chat-id` | файл chat id по умолчанию |
| `TELEGRAM_CHAT_ID` | — (пусто) | явный chat id, приоритетнее файла |
| `TELEGRAM_BRIDGE_ENABLED` | `false` | включить двусторонний мост (long polling) |
| `TELEGRAM_POLL_TIMEOUT` | `25` | таймаут getUpdates, сек |
| `TELEGRAM_ALLOWED_CHAT_IDS` | — (пусто) | allowlist chat id через запятую (пусто — все) |
| `TELEGRAM_SEND_COMMAND` | `sudo -n -u matrix /usr/local/bin/matrix-telegram-send` | fallback-команда отправки |
| `TELEGRAM_LONG_ANSWER_THRESHOLD` | `900` | длина ответа, после которой он уходит в Telegram |
| `TELEGRAM_OWNER_USER_IDS` | — (пусто) | owner user_id через запятую (также owner добавляется из `TELEGRAM_CHAT_ID`) |
| `TELEGRAM_ALLOWED_USER_IDS` | — (пусто) | allowlist пользователей; в allowlist-режиме даёт admin |
| `TELEGRAM_ACCESS_MODE` | `allowlist` | режим доступа: `allowlist`, `open`, `default-chat` |
| `TELEGRAM_BLOCKED_REPLY` | `true` | отвечать ли заблокированным пользователям |
| `TELEGRAM_BOT_USERNAME` | — (пусто) | имя бота для фильтра `/cmd@botname` |
| `TELEGRAM_RATE_LIMIT_PER_MIN` | `60` | лимит команд/сообщений в минуту на чат+пользователя |
| `TELEGRAM_RATE_LIMIT_BURST` | `20` | burst-лимит Telegram-команд |
| `TELEGRAM_COMMAND_LOG_ENABLED` | `true` | вести журнал Telegram-команд с редакцией секретов |
| `TELEGRAM_LOG_LINES_DEFAULT` | `60` | строк в `/logs` по умолчанию |
| `TELEGRAM_LOG_LINES_MAX` | `300` | максимум строк в `/logs` |
| `TELEGRAM_MAX_UPLOAD_MB` | `20` | лимит входящих файлов/фото/голоса, МБ |
| `TELEGRAM_MAX_VOICE_SECONDS` | `300` | лимит длительности голосового сообщения, сек |
| `TELEGRAM_ALERT_CHAT_ID` | — (пусто) | чат для алертов (по умолчанию `TELEGRAM_CHAT_ID`) |
| `TELEGRAM_ALERT_MUTE_MINUTES` | `60` | mute алертов по умолчанию, мин |
| `TELEGRAM_ALERT_CHECK_INTERVAL` | `60.0` | период runtime-проверки алертов, сек |
| `TELEGRAM_DIGEST_SECTIONS` | `server,work,jobs,personal` | секции утреннего/вечернего дайджеста |
| `TELEGRAM_VOICE_REPLIES_DEFAULT` | `off` | голосовые ответы по умолчанию (`off/on/auto/text/voice`) |
| `TELEGRAM_STT_PROVIDER` | — (пусто) | провайдер распознавания речи (`whisper`/`yandex`) |
| `TELEGRAM_STT_BASE_URL` | — (пусто) | URL STT-сервиса |
| `TELEGRAM_STT_MODEL` | — (пусто) | модель STT |
| `TELEGRAM_STT_API_KEY_PATH` | — (пусто) | файл ключа STT |
| `TELEGRAM_STT_API_KEY` | — (пусто) | явный ключ STT |
| `TELEGRAM_TTS_PROVIDER` | — (пусто) | провайдер синтеза речи (`yandex`/`speechkit`/OpenAI-совместимый) |
| `TELEGRAM_TTS_BASE_URL` | — (пусто) | URL TTS-сервиса |
| `TELEGRAM_TTS_MODEL` | — (пусто) | модель TTS |
| `TELEGRAM_TTS_VOICE` | — (пусто) | голос TTS (`filipp` для Yandex, `alloy` для OpenAI) |
| `TELEGRAM_TTS_FOLDER_ID` | — (пусто) | folder id Yandex SpeechKit |
| `TELEGRAM_TTS_API_KEY_PATH` | — (пусто) | файл ключа TTS |
| `TELEGRAM_TTS_API_KEY` | — (пусто) | явный ключ TTS |
| `TELEGRAM_MEDIA_DIR` | `/root/.cache/matrix-alice/telegram-media` | каталог временных медиа Telegram |
| `TELEGRAM_EXPORT_DIR` | `/root/.cache/matrix-alice/exports` | каталог временных экспортов |
| `TELEGRAM_EXPORT_TTL_SECONDS` | `3600` | TTL временных экспортов, сек |
| `TELEGRAM_EXPORT_MAX_MESSAGES` | `5000` | максимум реплик в экспорте |
| `TELEGRAM_WEBAPP_URL` | — (пусто) | URL кнопки «Открыть панель» в меню (private) |
| `MATRIX_LOG_PATH` | `/var/log/matrix-alice.log` | путь к логу Matrix для `/logs` |
| `OPENCODE_LOG_PATH` | — (пусто) | путь к логу OpenCode для `/logs` |
| `CADDY_LOG_PATH` | — (пусто) | путь к логу Caddy для `/logs` |
| `SECOND_HEALTH_TIMEOUT` | `2.0` | таймаут проверки второго сервера, сек |
| `SECOND_HEALTH_CACHE_SECONDS` | `60` | кэш метрик второго сервера, сек |
| `SCHEDULER_ENABLED` | `true` | включён ли планировщик напоминаний |
| `SCHEDULER_POLL` | `5.0` | период опроса планировщика, сек |
| `USER_TIMEZONE` | `Europe/Moscow` | таймзона напоминаний/календаря/тихих часов |
| `MORNING_BRIEF_TIME` | — (пусто) | время утренней сводки `HH:MM` |
| `MORNING_BRIEF_USER` | — (пусто) | user_id получателя утренней сводки |
| `PREFERENCES_ENABLED` | `true` | включены ли предпочтения/тихие часы |

### Watchdog, метрики, безопасность

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `WATCHDOG_ENABLED` | `true` | включён ли health-watchdog |
| `WATCHDOG_INTERVAL` | `300` | период проверки, сек |
| `DISK_WARN_PERCENT` | `85` | порог предупреждения по диску |
| `MEM_WARN_PERCENT` | `90` | порог предупреждения по памяти |
| `CERT_WARN_DAYS` | `14` | за сколько дней предупреждать об истечении сертификата |
| `WATCHDOG_DOMAIN` | `matrix.example.com` (legacy; в продакшене `matrix.example.com`) | домен для проверки TLS-сертификата |
| `METRICS_ENABLED` | `true` | записывать метрики ответов |
| `WEBHOOK_SKILL_ID` | `00000000-0000-0000-0000-000000000000` | ожидаемый skill_id |
| `WEBHOOK_VERIFY_SKILL_ID` | `true` | проверять skill_id |
| `WEBHOOK_USER_ALLOWLIST` | — (пусто) | allowlist user_id (пусто — все) |
| `WEBHOOK_RATE_LIMIT_PER_MIN` | `60` | устойчивый лимит запросов/мин на ключ |
| `WEBHOOK_RATE_LIMIT_BURST` | `20` | размер burst-корзины |
| `DEBUG_ENDPOINTS_ALLOW_REMOTE` | `false` | разрешить `/test`, `/jev`, `/stats` через прокси |
| `RISK_POLICY_ENABLED` | `true` | включена детерминированная риск-политика |

### Поля `Settings` без env-переменных

| Поле | По умолчанию | Назначение |
|---|---|---|
| `jev_cooldown_sec` | `60` | пауза circuit breaker Jev, сек |
| `max_tts` | `1200` | лимит символов TTS |
| `max_dialog_text` | `1000` | лимит текста ответа в Yandex Dialogs |
| `session_ttl` | `3600` | TTL OpenCode-сессии, сек |
| `cleanup_interval` | `120` | период очистки сессий, сек |
| `progress_interval` | `60` | период озвучки прогресса, сек |
| `progress_poll` | `15` | период опроса сообщений агента, сек |
| `dialog_mode_default` | `true` | стартовый режим диалога |
| `inline_wait_sec` | `0.0` | необязательное inline-ожидание для агента |
| `progress_start_delay` | `5.0` | задержка перед первым прогрессом, сек |
| `answer_trigger_delay` | `1.0` | задержка перед триггером ответа, сек |
| `host` | `127.0.0.1` | адрес webhook (можно `serve --host`) |
| `port` | `8080` | порт webhook (можно `serve --port`) |

### Файлы секретов и состояния

```
# Продакшен (основной сервер, Docker Compose):
/srv/services/matrix-alice/.env                  # env и секреты контейнера (deploy:devs, 600)
/srv/services/matrix-alice/data/matrix.sqlite3   # SQLite (в контейнере /data/matrix.sqlite3)
/srv/services/matrix-alice/data/yandex-session.json # кэш cookies/CSRF/device (в контейнере /data/...)
/root/.secrets/matrix-opencode-password          # пароль OpenCode (root)
/etc/matrix-opencode.env                         # OPENCODE_SERVER_PASSWORD для opencode-serve (root, 600)

# Значения по умолчанию для локального запуска (config.py):
/root/.secrets/opencode-deploy-password  # Basic Auth OpenCode (или OPENCODE_PASSWORD)
/root/.secrets/opencode-go-api-key       # ключ OpenCode Go (или OPENCODE_GO_API_KEY)
/root/.secrets/yandex-x-token            # Yandex x-token (или YANDEX_X_TOKEN)
/root/.secrets/jev-api-key               # опционально, платный Jev (JEV_API_KEY_PATH)
/root/.secrets/telegram-bot-token        # токен Telegram-бота (или TELEGRAM_BOT_TOKEN)
/root/.secrets/telegram-chat-id          # chat id по умолчанию (или TELEGRAM_CHAT_ID)
/root/.cache/matrix-alice/matrix.sqlite3 # SQLite-состояние (MATRIX_DB_PATH)
/root/.cache/matrix-alice/yandex-session.json # кэш cookies/CSRF/device
```

Права секретов — `600`, только root. В Docker-таргете значения передаются
через `/srv/services/matrix-alice/.env` (владелец `deploy:devs`, `600`),
данные — в `/data` (bind mount, владелец `deploy:deploy`, `750`): БД
`/data/matrix.sqlite3`, сессия `/data/yandex-session.json`, опционально
`/data/jev-api-key`.

## 12. Тесты и деплой

### Тесты

- `./scripts/test.sh` — `python3 -m unittest discover -s tests -t . -v`
  (stdlib, без сети и `requests`; HTTP-тест поднимает локальный сервер на
  случайном порту).
- Структура зеркалит пакет: `tests/core/{agent,dialogue,memory,planning,
  safety,telegram,text}`, `tests/integrations/{http,llm,storage,telegram,
  yandex}`, `tests/services/{agent,dialogue,identity,jobs,maintenance,
  memory,metrics,notifications,personal,preferences,security,telegram,
  watchdog}`, `tests/web/test_web.py`, `tests/test_config.py`; отдельно
  `tests/test_bootstrap_telegram.py`, `tests/test_config_telegram.py`,
  `tests/test_integration_improvements.py`, `tests/web/test_health_telegram.py`.
- Эталон промптов/констант — `tests/fixtures/prompt_snapshot.json`
  (проверяется `tests/core/dialogue/test_prompt_parity.py`).
- CI (`.github/workflows/ci.yml`): Python 3.12 и 3.13, установка
  `requirements.txt`, `python -m compileall -q src app.py`,
  `bash -n scripts/*.sh`, `./scripts/test.sh`.

### Деплой на старый VPS (legacy, systemd)

> Исторический путь: сервисы Matrix на втором сервере (`root@203.0.113.10`,
> `hostname matrix`) остановлены; продакшен работает на основном сервере.
> Скрипт оставлен для истории/отката.

`./scripts/deploy.sh`:

1. `compileall` по `src/` и `app.py`;
2. тесты (можно пропустить `SKIP_TESTS=1`);
3. pre-deploy бэкап кода на VPS в `/root/matrix-alice-backups/<timestamp>`
   (хранит последние `KEEP_BACKUPS=5`);
4. заливка `src/` и `app.py` в `/opt/matrix-alice/` через `tar` по ssh
   (без `__pycache__`), удаление старых плоских модулей и мусора;
5. копирование только `deploy/matrix-alice.env.example` (сам
   `/etc/matrix-alice.env` не трогается);
6. заливка `matrix-alice.service` и `opencode-serve.service`,
   `daemon-reload`, `restart matrix-alice`;
7. проверка `systemctl is-active` и smoke `GET http://127.0.0.1:8080/`
   (5 попыток); при ошибке — откат кода из `code.tar`, повторный restart и
   smoke.

`deploy/matrix-alice.service` запускает
`PYTHONPATH=/opt/matrix-alice/src /usr/bin/python3 -m matrix_alice serve`,
`WorkingDirectory=/opt/matrix-alice`, `EnvironmentFile=-/etc/matrix-alice.env`
(необязательный файл), лог в `/var/log/matrix-alice.log`.

### Деплой на основной сервер (Docker-таргет, продакшен)

- `deploy/docker/Dockerfile` — `python:3.12-slim`, `PYTHONPATH=/app/src`,
  копирует `src/`, `app.py`, ставит `requirements.txt`, healthcheck на
  `http://127.0.0.1:8080/`, запуск
  `python3 -m matrix_alice serve --host 0.0.0.0 --port 8080`.
- `deploy/docker/compose.yaml` — сервис `app` (проект `svc-matrix-alice`,
  образ `matrix-alice:local`), `env_file: .env` (обязателен),
  `user: "1001:1002"`, порт `100.64.0.10:8080:8080`, volume `./data:/data`,
  `read_only`, `tmpfs /tmp`, `cap_drop: ALL`, `no-new-privileges`,
  `mem_limit: 384m`, ограниченный json-file лог, healthcheck. На сервере
  управляется через `/srv/bin/svc` (например
  `sudo -u deploy /srv/bin/svc up matrix-alice`,
  `sudo -u deploy /srv/bin/svc logs matrix-alice`); сырой
  `docker compose` на сервере не используется.
- `deploy/docker/.env.example` — пример `.env` с путями `/data/*` и
  доменом `matrix.example.com` (заглушки `CHANGE_ME`).
- `scripts/provision_new_server.sh` — идемпотентная подготовка основного
  сервера (имя скрипта историческое): workspace
  `/home/developer/matrix-workspace`, секрет
  `/root/.secrets/matrix-opencode-password`, `/etc/matrix-opencode.env` +
  systemd override для `opencode-serve`, каталоги
  `/srv/services/matrix-alice` и `data`; не трогает DNS/Caddy.
- `scripts/deploy_new.sh` — syntax + тесты, подготовка каталогов, проверка
  `.env` (или загрузка из `ENV_FILE`), сборка контекста (Dockerfile,
  compose.yaml, `requirements.txt`, `app.py`, `src/`), загрузка, запуск
  `svc up matrix-alice` и smoke по `http://100.64.0.10:8080/`.

Продакшен перенесён на основной сервер (`https://matrix.example.com/`);
старый VPS `root@203.0.113.10` стал вторым сервером: сервисы Matrix
(`matrix-alice`, `caddy`, `opencode-serve`) там остановлены, работает
`hermes-gateway`. Актуальные планы — в [`roadmap.md`](roadmap.md).
Корневой `app.py` оставлен для обратной совместимости и локального запуска.


## 12. Архитектурные улучшения v3

1. **Гибридный ретривер памяти** — `core/memory/retrieval.py`
   (лексика + свежесть + важность + частота использования), расширенные
   поля фактов/сводок, query-aware `MemoryService.context_text` и бюджет
   символов (`MEMORY_CONTEXT_CHARS`).
2. **Жизненный цикл памяти** — инкрементальные сводки по диапазону
   транскрипта, ретенция транскрипта/фактов, `stats`/`prune`, расширенный
   автопрофиль.
3. **Общий `ContextBuilder`** — слои style/memory/profile/tasks/reminders/
   exchange_notes, дедупликация и бюджет `AGENT_CONTEXT_BUDGET_CHARS`;
   используется и `AgentRunner`, и `DirectRunner`.
4. **Управление контекстом OpenCode-сессий** — `context_usage`,
   `compact_session`, `session_inbox` в клиенте и `SessionContextManager`
   (compact с проверкой, ротация при `AGENT_CONTEXT_COMPACT_TOKENS`).
5. **Durable доставка** — `delivery_outbox` с exponential backoff, dedupe,
   max attempts и фоновым retry worker; offset Telegram хранится в SQLite.
6. **Устойчивость LLM** — `RetryPolicy`/`CircuitBreaker` для OpenCode и
   OpenCode Go, fallback-модель direct, состояние breaker в `/health`.
7. **Единый профиль и per-user таймзона** — `IdentityStore` + `LinkService`
   («код привязки», «привязать 123456», «отвязать профиль», «мой профиль»),
   миграция данных при связывании; часовой пояс в `preferences`
   («часовой пояс …») для персональных данных, сводки и планировщика.
8. **Безопасность** — профиль прав агента (deny секретов при создании
   сессии), редакция секретов в логах, аудит риск-операций/подтверждений/
   отказов (`audit_events`).
9. **Надёжные задачи и планировщик** — миграция `jobs`, восстановление
   stale/orphan при старте, «результат задачи N», ретенция; retry busy/
   failed agent-напоминаний с backoff, bounded executor, per-user tz.
10. **Операции** — `MaintenanceService` (ретенция и recovery), `/health`,
    `/readyz`, `/audit`, request-метрики и `trace_id` в логах/аудите.

**Автоматическая компакция контекста OpenCode** (глобальный плагин
`~/.config/opencode/plugins/context-compactor.ts`): каждые 10 минут
(`MATRIX_CONTEXT_COMPACT_INTERVAL_MS=600000`) проверяет активные и недавние
сессии (включая дочерние) и при контексте >150000 токенов
(`MATRIX_CONTEXT_COMPACT_THRESHOLD_TOKENS`) запрашивает компакцию
(`POST /api/session/<id>/compact`, `delivery: steer`). Есть файловая
блокировка и защита от повторного тика между изолированными instance
плагина; лог — `~/.local/state/opencode/context-compactor.log`.

## 13. Telegram-улучшения (2026-12-29)

  практическое руководство (команды, экраны, права, голос, экспорт,
  настройки) — [`telegram.md`](telegram.md).
- `TelegramStore` (`telegram_*` таблицы) хранит чаты/роли/настройки,
  callback-токены, журнал команд, шаблоны, экспорты, дедупликацию
  update и алерты; миграции профилей при связывании через `LinkService`.
- Расширенный `TelegramClient`: edit/delete, chat action, multipart
  media/download, rich/draft/checklist, команды/меню, webhook,
  обработка 429/403/409.
- `TelegramCommandRouter` + `TelegramReplyResponder` + `TelegramPolicy` +
  `TelegramActionService`: все команды плана, роли/доступ, rate limit,
  кнопки, подтверждения, журнал/аудит, голос/файлы, экспорт, экраны с кнопками.
- `TelegramAgentSettingsService`: живые каталоги OpenCode, валидация,
  приоритет `chat → channel(surface) → user → global`, отложенное
  применение, аудит.
- `TelegramVoiceService` (STT/TTS), `TelegramExportService` (md/json/csv с
  редакцией секретов), `TemplateService`, `TelegramAlertService`
  (дедуп/recovery/mute/runtime/watchdog), `DigestService` с секциями и
  per-user tz.
- `Application.start_background()` дополнительно запускает цикл алертов и синхронизацию `setMyCommands`; `/health` отдаёт
  `telegram`-компонент.
