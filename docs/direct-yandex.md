# Прямой голосовой путь: webhook → Яндекс Станция через Yandex Quasar API

Матрикс — самостоятельный ИИ-агент с каналами **Яндекс Станция** (голосовой
навык) и **Telegram** (уведомления и двусторонний мост). Голосовой цикл
работает напрямую через облачный Yandex Quasar API и не зависит от
отдельного TTS-сервера.

## Почему нужен триггер

Яндекс Диалоги работают по схеме «запрос → ответ» и дают навыку 4,5 секунды.
Агент работает дольше, поэтому webhook сразу отвечает подтверждением, а
готовый ответ хранит у себя. Чтобы Станция забрала ответ, её нужно заново
завести в навык командой «скажи ии агенту ответ» (значение `ANSWER_COMMAND`).

Раньше для этого использовались сторонние интеграции; теперь основной
сервер отправляет команду напрямую через облачный Yandex Quasar API.

## Схема

```
Яндекс Станция
   │  «спроси агент матрикс ...»
   ▼
webhook на основном сервере (https://matrix.example.com/)
   │  src/matrix_alice/web/http + services/dialogue/conversation.py
   │  RequestGuard: skill_id / allowlist / rate limit
   │  Jev решает: простой вопрос или задача с инструментами
   │  (если Jev недоступен — heuristic_decision из core/agent/classifier.py)
   ├─ простой вопрос → services/agent/direct.py → OpenCode Go
   │     (спекулятивный вызов параллельно с Jev; если успел за
   │      direct_inline_wait_sec — ответ сразу в webhook)
   ├─ задача/серверы/интернет → services/agent/agent.py → OpenCode agent
   │  готовый ответ
   ▼
services/dialogue/delivery.py
   ├─ Yandex Quasar (integrations/yandex/quasar.py): text_action / phrase_action
   ├─ Telegram (services/telegram/service.py): quiet / prefer_telegram /
   │  фон / длинный ответ > ПОРОГ
   └─ очередь повторов (retry worker раз в 30 с)
   │
   ▼
Станция слышит «скажи ии агенту ответ» → снова заходит в навык
   │
   ▼
навык произносит сохранённый ответ своим голосом
```

## Прямая линия

Скажите навыку «прямая линия». Пока линия открыта, разговор не обрывается:

- Сервер сам вызывает навык через колонку («скажи ии агенту связь», тот же
  путь, что и у поздних ответов). После ответа это происходит несколько раз
  подряд, чтобы микрофон снова открывался без «Алиса».
- Долгая задача: колонка время от времени говорит, что ещё работает и что
  делает; готовый ответ читается сразу.
- Длинный ответ читается весь, частями. Копия уходит в Telegram.
- «Спасибо» не заканчивает разговор. Закрыть: «выход», «пока», «хватит».
  «Обычный разговор» выключает линию.

Настройки: `ALICE_LINE=true` (линия открыта всегда), `LINE_LISTEN_ROUNDS` (3),
`LINE_LISTEN_SEC` (9), `LINE_WAIT_ROUNDS` (9), `LINE_PROGRESS_SEC` (20). Код:
`services/dialogue/line.py`.

Чего это не умеет и что не проверено на настоящей колонке:

- Микрофон не открыт постоянно: после паузы нужно дождаться, пока линия
  откроет его снова, или сказать «Алиса».
- «Алиса, стоп» и «хватит» Алиса может обработать сама и выйти из навыка.
- Звонки идут на колонку из `YANDEX_STATION_DEVICE_ID`, а не на ту, с которой
  говорят. С телефона линия не открывается.
- Всё держится на неофициальном Quasar API. Если команда сервера открывает
  новую сессию вместо продолжения текущей, линия закроется после первого
  звонка; в логе будет `line ping opened a new session`.

## Выбор модели

| Tier | Прямой путь (OpenCode Go) | Агент (OpenCode) |
|---|---|---|
| `quick` | `OPENCODE_GO_MODEL` (`deepseek-v4.1-flash-fast`) + `DIRECT_REASONING_EFFORT` (`low`) | `OPENCODE_AGENT_MODEL_QUICK` (`deepseek-v4.1-flash-fast`) + variant `low` |
| `standard` | `OPENCODE_GO_MODEL` (`deepseek-v4.1-flash-fast`) + `DIRECT_REASONING_EFFORT` (`low`) | `OPENCODE_AGENT_MODEL_STANDARD` (`deepseek-v4.1-flash-fast`) + variant `high` |
| `deep` | `DIRECT_DEEP_MODEL` (`deepseek-v4.1-flash`) + `DIRECT_DEEP_REASONING_EFFORT` (`high`) | `OPENCODE_AGENT_MODEL_DEEP` (`deepseek-v4.1-flash-fast`) + variant `max` |

Прямой путь отвечает через OpenCode Go
(`https://opencode.ai/inference/go/openai/v1/chat/completions`) и включается
только когда Jev (или heuristic fallback) вернул `execution=direct`,
`route=none`, нет control-команды, `risky` ниже порога и оценка
`telegram` ниже 0.7 (`should_answer_directly`), а ключ OpenCode Go задан.
Deep-вопросы используют более сильную модель с высоким thinking. При
сбое/пустом ответе прямого пути вопрос автоматически уходит агенту
(`DirectRunner.fallback_agent`), метрика пишет `detail="fallback"`.

## Спекуляция и inline wait

- **Спекуляция:** до/во время вызова Jev, если `should_speculate_direct`
  (guard в `core/agent/routing.py`) разрешает и прямой путь готов,
  `DirectRunner.speculate()` запускает модель в отдельном потоке. Ответ
  используется, только если Jev выбрал direct с тем же ключом модели и не
  было risky-подтверждения/сброса истории; иначе результат отбрасывается.
  Guard консервативный: пропускает длинные (>500 символов) и
  action-/технические запросы — это оптимизация, не safety-гейт.
- **Inline wait:** для простого вопроса в режиме диалога webhook ждёт
  готовый ответ до `DIRECT_INLINE_WAIT_SEC` (3.5 с) с дедлайном от начала
  запроса, чтобы уложиться в лимит Яндекса ~4.5 с. Если ответ успел —
  возвращается сразу в ответе навыка (триггер не нужен). Если нет —
  выбирается ack (`pick_ack`), а ответ доставляется фоном. Для фоновых
  задач inline-ожидание отключается.
- **Jev fallback:** при `JEV_ENABLED=false`, ошибке или circuit breaker
  (`jev_cooldown_sec`) используется `heuristic_decision()` — лексический
  классификатор с той же формой решения; в лог пишется
  `jev unavailable, using heuristic decision`.

## Guard и сессия

- **Webhook guard** (`services/security/request_guard.py`): проверяет
  `skill_id` в теле запроса (`WEBHOOK_SKILL_ID`, `WEBHOOK_VERIFY_SKILL_ID`),
  allowlist `WEBHOOK_USER_ALLOWLIST` и rate limit
  (`WEBHOOK_RATE_LIMIT_PER_MIN`/`WEBHOOK_RATE_LIMIT_BURST`). Отказ —
  `403 forbidden skill`, `403 forbidden user` или `429 rate limit exceeded`.
- **Отладка** `/test`, `/jev`, `/stats` доступна только локально: при
  `DEBUG_ENDPOINTS_ALLOW_REMOTE=false` запросы с `X-Forwarded-For`/
  `Forwarded` отклоняются; локальный `curl http://100.64.0.10:8080/...`
  с основного сервера работает (`127.0.0.1:8080` — внутри контейнера).
- **Сессия OpenCode на пользователя:** `services/dialogue/state.py` держит
  одну сессию на `user_id` с TTL `session_ttl` (1 час); при смене tier
  модель переключается через `POST /api/session/{id}/model`. Сброс
  («сброс») удаляет сессию; cleanup-поток чистит протухшие.
- **Кэш Yandex-сессии:** `integrations/yandex/quasar.py` хранит cookies,
  CSRF и device в `YANDEX_SESSION_PATH`; в продакшене это
  `/srv/services/matrix-alice/data/yandex-session.json` (в контейнере
  `/data/yandex-session.json`, права `600`), обновляет по фактическим
  401/403, CSRF берёт с `/iot` ↔ `/quasar`, без лишних логинов каждые
  5 минут и с фоновым `warm()` при старте.

## Telegram-маршрут и доставка

`DeliveryService` (`services/dialogue/delivery.py`) выбирает канал:

1. **Только Telegram** — если Telegram настроен и выполнено любое из:
   `transport == "telegram"` (мост), `force_telegram` (задача «в фоне»),
   `prefer_telegram` («пиши в телеграм»), `quiet` (тихий режим или тихие
   часы по `USER_TIMEZONE`). Если Telegram не настроен, условие не
   срабатывает и ответ остаётся голосовым (тихий режим — это
   маршрутизация, а не управление громкостью).
2. **Длинный ответ** — если Telegram настроен и `len(answer) >
   TELEGRAM_LONG_ANSWER_THRESHOLD` (900): полный текст уходит в Telegram,
   сохраняется `last_full_answer`, голосом читается краткая выжимка
   (`shorten_for_voice`, до ~400 символов). Команда «подробнее» отправляет
   `last_full_answer` ещё раз.
3. **Обычный путь** — как раньше: в режиме диалога команда
   `ANSWER_COMMAND` через Quasar `text_action`, при ошибке — `phrase_action`
   TTS; в push-режиме — TTS. При ошибке TTS — fallback в Telegram, затем
   очередь повторов (каждые 30 секунд пробует Telegram, затем Yandex).

Двусторонний мост (`services/telegram/service.py`, `TelegramBridge`)
включается `TELEGRAM_BRIDGE_ENABLED=true`; входящие сообщения и
callback-кнопки «Подтвердить»/«Отмена» обрабатываются как запросы с
`user_id = tg:<chat_id>`; для длинного polling нужен отдельный бот-токен
(один поллер на токен, иначе 409 Conflict). Подробнее —
[`features.md`](features.md).

## Что используется

- `src/matrix_alice/integrations/yandex/quasar.py` — прямой клиент Quasar API:
  - `text_action` — отправить Станции текстовую команду (до 100 символов);
  - `phrase_action` — озвучить текст голосом Алисы (части по
    `YANDEX_PHRASE_LIMIT` символов, по умолчанию 100).
- В продакшене на основном сервере значения передаются через
  `/srv/services/matrix-alice/.env` (не коммитится и не печатается):
  - `YANDEX_X_TOKEN` — долгоживущий x-token Яндекса (или файл по
    `YANDEX_X_TOKEN_PATH`, по умолчанию `/root/.secrets/yandex-x-token`);
  - `OPENCODE_GO_API_KEY` — ключ OpenCode Go для быстрых ответов на простые
    вопросы (или файл по `OPENCODE_GO_API_KEY_PATH`);
  - `TELEGRAM_BOT_TOKEN` — токен Telegram-бота для уведомлений/моста
    (опционально).
- `/srv/services/matrix-alice/data/yandex-session.json` — кэш
  cookie/CSRF/device (в контейнере `/data/yandex-session.json`, права
  `600`), обновляется автоматически из x-token.
- `/srv/services/matrix-alice/data/matrix.sqlite3` — SQLite-состояние
  (память, напоминания, настройки, метрики, jobs; в контейнере
  `/data/matrix.sqlite3`).
- `src/matrix_alice/services/dialogue/delivery.py` — маршрутизация
  Yandex/Telegram, длинные ответы, очередь повторов.

Отдельный TTS-сервер в голосовом цикле не участвует. Второй сервер
(`root@203.0.113.10`, `hostname matrix`, Tailscale `100.64.0.10`)
остаётся необязательной целью для SSH-задач: сервисы Matrix там
остановлены, работает `hermes-gateway`.

## Одноразовая авторизация

x-token получается по QR-коду в приложении Яндекс:

```bash
PYTHONPATH=src python3 -m matrix_alice login --out /path/to/yandex-x-token
# или совместимая обёртка:
python scripts/yandex_login.py --out /path/to/yandex-x-token
```

Скрипт откроет QR-картинку (на macOS) и сохранит токен в указанный файл.
Затем токен нужно передать на основной сервер:

- обновить значение `YANDEX_X_TOKEN` в
  `/srv/services/matrix-alice/.env` (владелец `deploy:devs`, права `600`),
  не печатая секрет в терминал и логи;
- либо положить файл в `/data` и указать `YANDEX_X_TOKEN_PATH`;
- перезапустить сервис:

```bash
ssh root@203.0.113.10 'sudo -u deploy /srv/bin/svc up matrix-alice'
```

Токен не печатается в лог. Если Яндекс его отзовёт или он истечёт,
повторите QR-вход.

## Проверка

```bash
ssh root@203.0.113.10 \
  'docker exec svc-matrix-alice-app-1 python3 -m matrix_alice yandex devices'
ssh root@203.0.113.10 \
  'docker exec svc-matrix-alice-app-1 python3 -m matrix_alice yandex command "скажи ии агенту помощь"'
ssh root@203.0.113.10 \
  'docker exec svc-matrix-alice-app-1 python3 -m matrix_alice yandex say "Проверка связи"'
```

Health webhook показывает `yandex_configured`, `direct_configured`,
`telegram_configured`, `memory_enabled`, `metrics_enabled`,
`scheduler_running`:

```bash
ssh root@203.0.113.10 'curl -sS http://100.64.0.10:8080/'
# или публично:
curl -sS https://matrix.example.com/
```

Успешная отправка команды видна в логах контейнера:

```bash
ssh root@203.0.113.10 \
  'sudo -u deploy /srv/bin/svc logs matrix-alice | grep -E "Yandex|answer trigger|pull answer" | tail -20'
```

```
Yandex command скажи ии агенту ответ
answer trigger sent ...
pull answer ...
```

## Ограничения

- Quasar API неофициальный (тот же, что использует интеграция
  AlexxIT/YandexStation). Яндекс может изменить его без предупреждения.
- Основной путь использует голос, выбранный в навыке. `phrase_action` —
  только запасной TTS голосом Алисы, если текстовая команда не отправилась.
- Выбор комнаты/устройства, громкость и тихие часы на самой колонке не
  реализованы; «тихий режим» лишь перенаправляет ответы в Telegram, если он
  настроен.
- Для деплоя webhook на основном сервере используются `src/matrix_alice/`,
  `app.py` (или запуск `python3 -m matrix_alice serve`), `requests`,
  `deploy/docker/` (`Dockerfile`, `compose.yaml`, `.env.example`) и
  `/srv/bin/svc`. Сторонний TTS-сервер не требуется.
