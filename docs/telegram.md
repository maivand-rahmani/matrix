# Telegram-канал Matrix Alice

Практическое руководство по Telegram-боту: команды, настройки агента и
моделей, экраны и кнопки, голос, уведомления, алерты, экспорт и
эксплуатация. План развития и история решений — в
[`telegram-improvement-plan.md`](telegram-improvement-plan.md); общая
архитектура — в [`architecture.md`](architecture.md).

> Реализовано 2026-12-29. Обычный текст без `/` по-прежнему уходит в
> диалог ассистента (как через Яндекс Станцию), а слэш-команды и rich-UI
> работают поверх того же `ConversationService` и SQLite-хранилищ.

---

## 1. Что умеет бот

- **Диалог:** обычный текст и голосовые сообщения (STT), кнопки только там,
  где они нужны (пульт колонки, подтверждение опасных операций).
  Markdown в ответах ассистента рендерится через Telegram Rich Messages
  (заголовки, списки, таблицы, код) с безопасным HTML/текстовым fallback.
- **Команды:** короткое меню `/` (`setMyCommands`, на русском и английском),
  остальные слэш-команды по `/help all`; поддержка `/cmd@botname`, алиасов и
  `/help <команда>`.
- **Агент и модель:** просмотр и переключение агента OpenCode и моделей
  direct/agent/voice/text с живой валидацией через `/api/agent` и
  `/api/model`.
- **Экраны с кнопками:** колонка, сегодня, дела, напоминания, работа, сервер,
  память, проверки и настройки (раздел 5); ответы на языке пользователя.
- **Персональные данные:** напоминания, задачи, заметки, календарь, сводка
  на сегодня, утренний/вечерний дайджест.
- **Сервер:** `/status`, `/sessions`, `/servers`, `/logs`, `/disk`,
  `/uptime`, `/alerts` с редакцией секретов.
- **Память и поиск:** `/memory`, `/search` по диалогу/фактам/заметкам,
  `/export` в Markdown/JSON/CSV без секретов.
- **Быстрые шаблоны:** `/templates` (встроенные и пользовательские).
- **Уведомления:** `/notify` (вкл/выкл, тихие часы) и `/voice`
  (голосовые ответы off/on/auto).
- **Безопасность:** роли `owner/admin/user/readonly`, allowlist, rate limit,
  журнал команд, аудит, одноразовые callback-токены с проверкой владельца.
- **Эксплуатация:** `/health`-компонент `telegram`, цикл алертов, синхронизация меню команд, восстановление offset
  поллинга из SQLite.

---

## 2. Команды

Полный каталог — `core/telegram/commands.py`. Все команды имеют краткую
справку; `/help` показывает категории, `/help <команда>` — использование,
алиасы и права.

### Основное и работа

| Команда | Что делает |
|---|---|
| `/start`, `/menu` | Главный экран с кнопками. `/start link_<код>` привязывает профиль. |
| `/music [фраза]` | Пульт колонки; с текстом отправляет фразу Алисе. |
| `/help [команда]` | Список команд по категориям или подробная справка. |
| `/ping`, `/version` | Живость и версия/аптайм процесса. |
| `/status [full\|server\|work\|jobs]` | Сводка сервисов, OpenCode, Telegram, диска, памяти, работ и задач. |
| `/sessions [refresh\|<id>\|save <имя>\|load <имя>]` | Активные и недавние сессии OpenCode: проект, агент, модель, статус, время, токены/стоимость. |
| `/agent [list [фильтр]\|set <id>\|reset]` | Текущий/список/переключение агента OpenCode. |
| `/model [list [agent\|direct] [провайдер]\|set <provider/model[/variant]>\|direct set <model[/effort]>\|reset [agent\|direct]\|voice set …\|text set …]` | Модели агента, прямого пути и поверхностей voice/text. |
| `/context [session_id]` | Токены контекста, порог компакции, последние компакции и размер памяти. |
| `/compact [status\|now]` | Статус компакции или ручной запуск сжатия активной сессии. |
| `/reset [confirm]`, `/new`, `/session <имя\|id>` | Сброс/новая/именованная сессия OpenCode. Память не очищается. |
| `/jobs [active\|recent]`, `/result <id>`, `/cancel` | Журнал фоновых задач, результат задачи, остановка текущей задачи. |
| `/ask <текст>` | Отправить текст в обычный диалог, даже если он начинается с `/`. |

### Память, файлы и персональные данные

| Команда | Что делает |
|---|---|
| `/memory [list\|search <q>\|add <факт>\|forget <q>\|clear]` | Просмотр, поиск, добавление и удаление фактов памяти. |
| `/search <запрос>` | Поиск по транскрипту диалога, фактам памяти и заметкам. |
| `/notes [list\|add <текст>\|show <id>\|edit <id> <текст>\|del <id\|текст>\|clear]` | Управление заметками. |
| `/export [dialogue\|notes\|all\|memory\|personal] [md\|json\|csv] [дней]` | Файл экспорта (Markdown/JSON/CSV) с редакцией секретов. |
| `/templates [list\|run <имя>\|add <имя> <текст>\|del <имя>]` | Встроенные и пользовательские шаблоны поручений. |
| `/remind [list\|add <текст>\|done <id>\|del <id\|текст>\|clear]` | Напоминания с учётом часового пояса. |
| `/tasks [list\|add <текст>\|done <id\|текст>\|del <id\|текст>\|clear]` | Список дел. |
| `/calendar [today\|tomorrow\|week\|add <текст>]` | Локальный календарь. |
| `/today` | Напоминания, задачи и события на сегодня. |
| `/digest [morning\|evening\|preview]` | Утренняя/вечерняя сводка: планы, работы, задачи, сервер. |

### Сервер, настройки и безопасность

| Команда | Что делает |
|---|---|
| `/servers [main\|second]` | Метрики и сервисы основного и второго сервера. |
| `/logs [service] [lines]` | Хвост лога с редакцией секретов (admin/owner). |
| `/disk [data]`, `/uptime` | Диск и аптайм процесса/хоста. |
| `/alerts [status\|mute <минут>\|unmute\|test]` | Статус/тихий режим/тест алертов (admin/owner). |
| `/settings`, `/profile`, `/whoami` | Эффективные настройки, профиль/привязка, chat/user id и роль. |
| `/style short\|normal\|detailed` | Стиль ответов для чата. |
| `/voice [on\|off\|auto]` | Голосовые ответы/распознавание. |
| `/notify [on\|off\|status\|quiet <HH:MM-HH:MM>\|off quiet]` | Проактивные уведомления и тихие часы чата. |
| `/link [код]`, `/unlink` | Связка/отвязка профилей Yandex↔Telegram. |
| `/audit [limit]` | Журнал команд и событий аудита (admin/owner). |

---

## 3. Настройки агента и модели

### Поверхности и приоритет

Поверхности: `yandex_voice`, `telegram_text`, `telegram_voice`.
Приоритет значений: **чат → канал (поверхность) → пользователь
(канонический профиль) → глобальные настройки `Settings`**. Для
`telegram_voice` при отсутствии значения используется настройка
`telegram_text`.

Ключи настроек: `agent`, `agent_model`, `direct_model`, `response_style`,
`notify`, `voice_replies`. Команды `/agent set` и `/model set` пишут в
scope чата; `/model voice set` и `/model text set` — в scope канала
(поверхности).

### Валидация и применение

- Каталог агентов берётся живьём из OpenCode `GET /api/agent`; служебные
  (`compaction`, `title`, `summary`, hidden) скрыты, включить их можно
  только `--force` от admin/owner.
- Модели проверяются по `GET /api/model` (agent) или каталогу OpenCode Go
  (direct, с offline-fallback на настроенные модели). Формат:
  `provider/model[/variant]` для агента, `model[/effort]` для direct.
- Результат сохраняется в `channel_settings`; при активной задаче смена
  откладывается до её завершения. Смена агента у существующей сессии может
  потребовать ротации сессии (сообщение об этом возвращается в ответе).
- Изменения пишутся в аудит (`telegram_agent_set`, `telegram_model_set`,
  сбросы).

---

## 4. Кнопки, callback-и и подтверждения

- Inline-кнопки используют служебные данные `cmd:...` для простых команд и
  непрозрачные одноразовые токены `act:<token>` для действий с payload
  (подтверждение, установка агента/модели, удаление и т.п.).
- Токены хранятся в `telegram_actions` с TTL (по умолчанию 900 с, для
  подтверждения 600 с), привязаны к `user_id`/`chat_id` и помечаются
  использованными при первом нажатии. В degraded mode без SQLite работает
  ограниченный in-memory fallback.
- Права и владелец проверяются по `from.id` callback-запроса, а не только
  по чату; повторное нажатие не выполняет действие дважды.
- Под ответом ассистента кнопки есть только по делу: пульт колонки после
  команды колонке, «Да» / «Нет» при подтверждении.
- Ответы на нажатия отправляются через `answerCallbackQuery` (toast или
  alert).

---

## 5. Экраны и кнопки

### Mini App

Если задан `TELEGRAM_MINIAPP_URL`, на экранах владельца есть кнопка, которая
открывает ту же страницу приложением внутри Telegram. Адрес должен быть
публичным `https://` и вести на `/app` этого сервера. Без него всё работает
обычными экранами с кнопками.

Виджеты сообщений выключены: Telegram не принимает их от обычных ботов.

**Погода** (`/weather`, инструмент агента `weather`) берётся из Open-Meteo без
ключа; туда уходит только название города. Город: `/weather Казань` в чате,
иначе `WEATHER_CITY`, иначе город из `USER_TIMEZONE`. `WEATHER_CITY=off`
выключает погоду.

### Текстовые экраны

Обычное сообщение с inline-кнопками, которое меняется на месте
(`services/telegram/panels.py`). Работает в любом клиенте Telegram.

| Экран | Что показывает | Кнопки |
|---|---|---|
| Главный (`/menu`, `/start`) | Кнопки всех разделов. | Переход в раздел. |
| Погода (`/weather`) | Сейчас и на завтра. | Обновить. |
| Колонка (`/music`) | Пульт Алисы. | Назад, пауза, играть, дальше, тише, громче, стоп, «Моя волна», спокойное, бодрое. |
| Сегодня (`/today`) | События (CalDAV и локальные), напоминания, дела. | Дела, напоминания, обновить. |
| Дела (`/tasks`) | Список дел. | Выполнить, удалить. |
| Напоминания (`/remind`) | Список напоминаний. | Отложить на час, удалить. |
| Работа (`/sessions`, `/jobs`) | Сессии OpenCode, фоновые и упавшие задачи. | Результат задачи, повторить, подробнее, убрать, остановить сессии. |
| Сервер (`/status`, `/servers`) | Диск, память, нагрузка, службы, TLS. | Логи (владелец), обновить. |
| Память (`/memory`) | Что ассистент помнит. | Обновить. |
| Проверки (`/watch`) | Что ассистент сам проверяет, когда смотрел в последний раз (только владельцу в личном чате). | Проверить сейчас, пауза / включить. |
| Настройки (`/settings`, `/voice`) | Язык и голосовые ответы. | Режим голоса, новый разговор. |

### Кнопки внизу и выбор вместо команд

- Под полем ввода закреплены кнопки «Меню», «Колонка», «Сегодня», «Дела»,
  «Работа», «Настройки». Они появляются после первого сообщения владельца в
  личном чате; убрать или вернуть их можно в «Настройках».
- Если команде не хватает слова (`/style`, `/tasks add`, `/result`),
  открывается нужный экран с кнопками, а не строка «Использование».
- Когда агент спрашивает и вариантов несколько, под ответом появляются
  кнопки (`offer_choices`). Нажатие равно такому же сообщению. Пока ждёт
  подтверждение действия, старые кнопки не срабатывают.
- `/style` меняет длину ответов и действует на агента.

Под ответом ассистента, который отдал команду колонке, появляется тот же
пульт. Нажатие кнопки отправляет команду сразу, без модели. Колонка не
сообщает, выполнила ли команду, поэтому бот говорит только «отправил».
Пульт доступен тем же людям, что и сам ассистент.

**Язык.** Бот отвечает на языке последнего сообщения (русский или
английский); пока сообщений не было — по языку приложения Telegram. Кнопки,
экраны и частые ошибки переведены; ответы редких служебных команд
(`/agent`, `/model`, `/notes` и т.п.) пока только на русском.

**Меню `/`** короткое: `menu`, `music`, `weather`, `today`, `tasks`, `remind`,
`sessions`, `status`, `new`, `watch`, `settings`, `help`. Остальные команды работают,
полный список — `/help all`.

### Rich-ответы

Обычные ответы ассистента без `parse_mode`, содержащие Markdown,
отправляются через `sendRichMessage` с HTML, собранным безопасным
конвертером: заголовки, списки, таблицы, цитаты, код, ссылки, чекбоксы.
Сырой HTML из текста экранируется; ссылки с `javascript:`/`data:` не
становятся ссылками; медиа и встроенные `tg-button` из недоверенного текста
запрещены. Лимит rich-сообщения — 32768 символов; длинные ответы делятся на
части с сохранением валидной разметки.

Если метод недоступен или Telegram вернул явный отказ парсинга/формата,
ответ переводится в стандартный HTML (`parse_mode=HTML`, до 4096 символов)
или текст; rich-теги (`h1`, `table`, `ul`, `input` и т.п.) перед этим
понижаются до поддерживаемых `<b>`, `<i>`, `<code>`, `<pre>`, `<blockquote>`
и текстовых маркеров. При неоднозначной сетевой ошибке, 5xx, 429 или
ошибке доступа повторная отправка другим методом не выполняется, чтобы не
создать дубль. Редактирование сообщений и callback-ответы остаются на
стандартном `editMessageText`/HTML. Флаги `reply_markup`, `reply_to`,
`message_thread_id`, `protect_content` и `disable_notification`
сохраняются; вложения и голосовые ответы отправляются отдельно.

## 6. Голос, вложения, поиск и экспорт

### Голосовые сообщения и ответы

- Входящие `voice` скачиваются через `getFile`/`download_file` (лимиты:
  `TELEGRAM_MAX_VOICE_SECONDS` = 300 с, `TELEGRAM_MAX_UPLOAD_MB` = 20 МБ),
  распознаются STT и обрабатываются как текст/команда.
- STT: `TELEGRAM_STT_PROVIDER` (`whisper`/OpenAI-совместимый URL или
  `yandex` SpeechKit), `TELEGRAM_STT_BASE_URL`, `TELEGRAM_STT_MODEL`,
  ключ через `TELEGRAM_STT_API_KEY_PATH` или `TELEGRAM_STT_API_KEY`.
- TTS: `TELEGRAM_TTS_PROVIDER` (`yandex`/`speechkit` или
  OpenAI-совместимый), `TELEGRAM_TTS_BASE_URL`, `TELEGRAM_TTS_MODEL`,
  `TELEGRAM_TTS_VOICE` (по умолчанию `filipp` для Yandex / `alloy` для
  OpenAI), `TELEGRAM_TTS_FOLDER_ID` (Yandex), ключ через
  `TELEGRAM_TTS_API_KEY_PATH`/`TELEGRAM_TTS_API_KEY`.
- Режим `/voice on|off|auto` (или `voice_replies` в настройках): `on` —
  озвучивать ответы, `auto` — только на поверхность `telegram_voice`,
  `off` — только текст. Если провайдер не настроен, ответ остаётся
  текстовым.
- Медиа временно складываются в `TELEGRAM_MEDIA_DIR`.

### Вложения и поиск

- Документы/фото до `TELEGRAM_MAX_UPLOAD_MB` скачиваются в `media_dir` и
  передаются в диалог (подпись/имя файла учитываются).
- `/search` ищет по транскрипту (`memory_store.search_transcript`), фактам
  (`search_facts`) и заметкам.

### Экспорт

- `/export [kind] [fmt] [days]`: `kind` = `dialogue|notes|all|memory|personal`
  (синоним `personal`), `fmt` = `md|json|csv`; `days` ограничивает
  транскрипт по времени.
- Экспорт собирается из `memory_store`/`personal_store`, все строки
  проходят `redact_text` (включая вложенные поля JSON), лимит
  `TELEGRAM_EXPORT_MAX_MESSAGES` (5000). Файл отправляется `sendDocument`;
  подпись содержит только тип и количество записей.
- Временные файлы в `TELEGRAM_EXPORT_DIR` чистятся по
  `TELEGRAM_EXPORT_TTL_SECONDS` (3600 с).

### Шаблоны

`/templates` содержит встроенные шаблоны («проверь сервер», «покажи
работы», «утренняя сводка», «проверь бэкапы», «статус системы») и
пользовательские (`telegram_templates`); `/templates run <имя> <аргументы>`
подставляет `{args}` или добавляет «Дополнительно: …».

---

## 7. Дайджест, уведомления и алерты

- `TelegramDigest`/`DigestService` поддерживает секции
  `TELEGRAM_DIGEST_SECTIONS=server,work,jobs,personal`: состояние сервера,
  работы OpenCode, фоновые задачи за день, личные дела/напоминания/события;
  результат ограничен 800 символами и учитывает часовой пояс пользователя.
- `TelegramAlertService`:
  - о проблеме сервера сообщает один раз и не повторяет, пока она не
    исчезнет; тогда пишет «Проблема устранена: …»;
  - mute на минуты (`/alerts mute 60`, по умолчанию
    `TELEGRAM_ALERT_MUTE_MINUTES` = 60), critical-алерты mute обходят;
  - учёт `/notify off` и тихих часов чата (кроме critical);
  - runtime-проверки: degraded/error/open компоненты, backlog/failed в
    outbox, серия сбоев компакции контекста (`>= 2`);
  - алерты watchdog (`handle_issues`) с кнопками «Статус», «Логи»,
    «Mute 1 ч», «Проверить»;
  - чат алертов — `TELEGRAM_ALERT_CHAT_ID`, иначе `TELEGRAM_CHAT_ID`.
- `/alerts [status|mute <минут>|unmute|test]` — только admin/owner.

### Упавшие задачи и разбор сбоев

- О каждой упавшей задаче приходит одно сообщение: что не выполнилось и
  почему, с кнопками «Повторить», «Убрать», «Подробнее». Если накопилось
  больше трёх, приходит одна сводка с кнопкой «Убрать все».
- Перед сообщением агент сам разбирается: ошибка задачи, строки с ошибками
  из логов (секреты вырезаны), отвечает ли OpenCode, диск, память и службы.
  Модель при этом не получает инструментов и ничего не меняет.
- Если причину можно исправить работой на сервере, появляется кнопка
  «Исправить», а в сообщении написано, что именно она сделает. Без нажатия
  ничего не запускается; опасные действия и после этого спрашивают «да».
- Сам агент повторяет задачу только если сбой временный (тайм-аут, сеть),
  просьба лишь читала данные и это не серверная задача. Повтор идёт с
  инструментами только для чтения.
- Так же агент разбирается с проблемами сервера из проверок выше.
- Упавшие задачи видны на экране «Работа» (`/jobs`), там же их можно
  повторить или убрать.
- `/notify off` выключает проактивные уведомления чата; ответы на команды
  приходят всегда.

---

## 8. Доступ, роли и журнал

| Роль | Как назначается | Что может |
|---|---|---|
| `owner` | `TELEGRAM_OWNER_USER_IDS` или `TELEGRAM_CHAT_ID` | Всё, включая admin-команды и force для скрытых агентов. |
| `admin` | `TELEGRAM_ALLOWED_USER_IDS` (в allowlist-режиме) или роль в `telegram_chats` | Админ-команды `/logs`, `/alerts`, `/audit`, настройки в группах. |
| `user` | Разрешённый allowlist-пользователь/чат или `TELEGRAM_ACCESS_MODE=open` | Обычные команды и диалог. |
| `readonly` | Роль в `telegram_chats` | Только безопасные read-only команды (`status`, `sessions`, `help`, `disk`, `servers`, `jobs`, `search`, `calendar`, …). |
| `blocked` | Нет в allowlist, группа без allowlist, роль `blocked` | Отказ; ответ зависит от `TELEGRAM_BLOCKED_REPLY`. |

- `TELEGRAM_ACCESS_MODE`: `allowlist` (по умолчанию), `open` или
  `default-chat`. В `allowlist` пустой allowlist разрешает личные чаты;
  группы без allowlist блокируются. Админ-команды проверяются fail-closed.
- Rate limit per chat+user: `TELEGRAM_RATE_LIMIT_PER_MIN` (60) и
  `TELEGRAM_RATE_LIMIT_BURST` (20).
- Журнал команд (`telegram_command_log`) включается
  `TELEGRAM_COMMAND_LOG_ENABLED=true`, значения проходят редакцию секретов;
  `/audit [limit]` показывает последние записи и события `audit_events`.
- Дедупликация update — `telegram_processed_updates` (по `update_id`).

---

## 9. Контекст и его сжатие

- `/context [session_id]` показывает токены контекста, порог
  `AGENT_CONTEXT_COMPACT_TOKENS` (150000), последние компакции, inbox и
  размер памяти/сводок.
- `/compact status` — статус; `/compact now` — ручной запуск
  `compact_session`, если сессия не занята (во время задачи — безопасный
  отказ).
- `SessionContextManager` автоматически компактит/ротирует сессию по
  порогу; при серии сбоев (`consecutive_failures >= 2`) поднимается
  runtime-алерт `context:compaction`, видимый в `/alerts` и `/health`.
- Глобальный плагин OpenCode (`~/.config/opencode/plugins/context-compactor.ts`)
  раз в 10 минут компактит сессии с контекстом > 150k токенов (см.
  roadmap); `last-tick` guard защищает от дублей.

---

## 10. Хранилище

Таблицы `TelegramStore` (`integrations/storage/telegram_store.py`):

- `telegram_chats` — чат, тип, пользователь, канонический профиль, роль,
  `notifications_enabled`, `muted_until`, `quiet_start`, `quiet_end`;
- `channel_settings` — override-настройки по scope/surface;
- `telegram_actions` — одноразовые callback-токены (owner/TTL/payload);
- `telegram_command_log` — журнал команд с редакцией;
- `telegram_templates` — пользовательские шаблоны;
- `telegram_export_jobs` — метаданные экспортов;
- `telegram_processed_updates` — дедупликация update_id;
- `telegram_alert_state` — активные алерты, dedupe и mute.

При связывании Yandex↔Telegram (`LinkService`) чаты, настройки и шаблоны
переносятся на канонический профиль (`migrate_chat_canonical`,
`migrate_user_settings`, `migrate_user_templates`).

---

## 11. Конфигурация

Новые Telegram-переменные (полный список всех `Settings` — в
[`architecture.md`](architecture.md#11-конфигурация-и-секреты); примеры —
в `deploy/docker/.env.example` и `deploy/matrix-alice.env.example`):

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `TELEGRAM_OWNER_USER_IDS` | — | owner user_id через запятую (канонические `tg:...` тоже понимаются). |
| `TELEGRAM_ALLOWED_USER_IDS` | — | allowlist пользователей; в allowlist-режиме даёт admin. |
| `TELEGRAM_ACCESS_MODE` | `allowlist` | Режим доступа: `allowlist`, `open`, `default-chat`. |
| `TELEGRAM_BLOCKED_REPLY` | `true` | Отвечать ли заблокированным пользователям. |
| `TELEGRAM_BOT_USERNAME` | — | Имя бота для фильтра `/cmd@botname`. |
| `TELEGRAM_RATE_LIMIT_PER_MIN` | `60` | Лимит команд/сообщений в минуту на чат+пользователя. |
| `TELEGRAM_RATE_LIMIT_BURST` | `20` | Burst-лимит. |
| `TELEGRAM_COMMAND_LOG_ENABLED` | `true` | Журнал Telegram-команд. |
| `TELEGRAM_LOG_LINES_DEFAULT` | `60` | Строк в `/logs` по умолчанию. |
| `TELEGRAM_LOG_LINES_MAX` | `300` | Максимум строк в `/logs`. |
| `TELEGRAM_MAX_UPLOAD_MB` | `20` | Лимит входящих файлов/голоса, МБ. |
| `TELEGRAM_MAX_VOICE_SECONDS` | `300` | Лимит длительности голосового, сек. |
| `TELEGRAM_ALERT_CHAT_ID` | — | Чат для алертов (по умолчанию `TELEGRAM_CHAT_ID`). |
| `TELEGRAM_ALERT_MUTE_MINUTES` | `60` | Mute алертов по умолчанию, мин. |
| `TELEGRAM_ALERT_CHECK_INTERVAL` | `60.0` | Период runtime-проверки алертов, сек. |
| `TELEGRAM_DIGEST_SECTIONS` | `server,work,jobs,personal` | Секции дайджеста. |
| `TELEGRAM_VOICE_REPLIES_DEFAULT` | `off` | Голосовые ответы по умолчанию: `off/on/auto/text/voice`. |
| `TELEGRAM_STT_PROVIDER` | — | Провайдер STT (`whisper`/`yandex`). |
| `TELEGRAM_STT_BASE_URL` | — | URL STT. |
| `TELEGRAM_STT_MODEL` | — | Модель STT. |
| `TELEGRAM_STT_API_KEY_PATH` | — | Файл ключа STT. |
| `TELEGRAM_STT_API_KEY` | — | Явный ключ STT. |
| `TELEGRAM_TTS_PROVIDER` | — | Провайдер TTS (`yandex`/`speechkit`/OpenAI-совместимый). |
| `TELEGRAM_TTS_BASE_URL` | — | URL TTS. |
| `TELEGRAM_TTS_MODEL` | — | Модель TTS. |
| `TELEGRAM_TTS_VOICE` | — | Голос TTS (`filipp`/`alloy` по умолчанию). |
| `TELEGRAM_TTS_FOLDER_ID` | — | Folder ID Yandex SpeechKit. |
| `TELEGRAM_TTS_API_KEY_PATH` | — | Файл ключа TTS. |
| `TELEGRAM_TTS_API_KEY` | — | Явный ключ TTS. |
| `TELEGRAM_MEDIA_DIR` | `/root/.cache/matrix-alice/telegram-media` | Каталог временных медиа. |
| `TELEGRAM_EXPORT_DIR` | `/root/.cache/matrix-alice/exports` | Каталог временных экспортов. |
| `TELEGRAM_EXPORT_TTL_SECONDS` | `3600` | TTL временных экспортов, сек. |
| `TELEGRAM_EXPORT_MAX_MESSAGES` | `5000` | Максимум реплик в экспорте. |
| `TELEGRAM_WEBAPP_URL` | — | URL кнопки «Открыть панель» в меню (если задан, private). |

---

## 12. Health, эксплуатация и проверка

- `GET /health` (и `/`) отдаёт компонент `telegram`: `configured`,
  `bot_configured`, `access_mode`, `alerts_active`, `alerts_muted`,
  `status` (`degraded`, если настроен, но нет токена
  бота).
- При старте, если есть токен бота, выполняется синхронизация
  `setMyCommands` (и при необходимости меню); ошибки логируются и не
  роняют сервис.
- Long polling использует `allowed_updates = message, callback_query`;
  offset сохраняется в `bridge_state`.
- Полезные команды диагностики на сервере (без вывода секретов):

```bash
sudo -u deploy /srv/bin/svc ps matrix-alice
sudo -u deploy /srv/bin/svc logs matrix-alice | tail -n 100
curl -sS http://100.64.0.10:8080/health | python3 -m json.tool
```

- Ручной чек-лист в Telegram — раздел 11.2 плана. Автотесты:
  `tests/core/telegram/`, `tests/services/telegram/`,
  `tests/integrations/telegram/`, `tests/web/test_health_telegram.py`,
  `tests/test_bootstrap_telegram.py`, `tests/test_config_telegram.py`.

---

## 13. Ограничения и заметки

- Кнопки-ссылки на веб есть, только если задан `TELEGRAM_WEBAPP_URL` или
  `TELEGRAM_MINIAPP_URL`.
- Пока ответ пишется, в личном чате виден черновик (`sendMessageDraft`,
  отключается `BRAIN_STREAM=0`).
- Колонка не подтверждает выполнение команд, поэтому бот не может знать,
  заиграла ли музыка.
- STT/TTS требуют внешнего провайдера и ключей; без них голосовые
  сообщения возвращают понятную ошибку, а ответы остаются текстовыми.
- В Docker-контейнере `/logs` читает только смонтированный/доступный файл
  (`MATRIX_LOG_PATH`, `OPENCODE_LOG_PATH`, `CADDY_LOG_PATH`); системные
  логи хоста могут быть недоступны — команда честно сообщает об этом.
- Лимиты Telegram (сообщение 4096, подпись 1024, callback ≤64 байт,
  rich-сообщение 32768 символов) проверяются в коде
  и тестах; при превышении используются разбиение/обрезка/fallback.
- Rich-ответы требуют поддержки `sendRichMessage` на стороне Telegram; при
  явном отказе включается стандартный HTML/текст. Сетевая ошибка не
  повторяется через другой метод, поэтому доставка в таком случае остаётся
  неопределённой и требует ручной проверки.
- Полный список служб хоста и второй сервер без внешнего read-only exporter
  недоступны из контейнера и показываются как «нет данных».
