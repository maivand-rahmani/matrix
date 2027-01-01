"""Slash command parser and the Telegram command catalog."""

from __future__ import annotations

import re
from dataclasses import dataclass

_COMMAND_TOKEN_RE = re.compile(r"^/([A-Za-z0-9_\u0400-\u04FF]+)(?:@([A-Za-z0-9_]+))?$")


@dataclass(frozen=True)
class CommandSpec:
    name: str
    description: str
    usage: str = ""
    category: str = "work"
    roles: tuple[str, ...] = ("user",)
    aliases: tuple[str, ...] = ()
    detailed: str = ""
    in_menu: bool = True
    # Shown to people who write in English.
    description_en: str = ""


@dataclass(frozen=True)
class Command:
    name: str
    args: tuple[str, ...]
    raw_args: str
    raw: str
    target_bot: str = ""

    def is_for_bot(self, bot_username: str = "") -> bool:
        if not self.target_bot:
            return True
        if not bot_username:
            return True
        return self.target_bot.casefold() == bot_username.lstrip("@").casefold()

    def arg(self, index: int, default: str = "") -> str:
        try:
            return self.args[index]
        except IndexError:
            return default

    @property
    def subject(self) -> str:
        """Lowercased first argument (used for subcommands)."""
        return self.arg(0).lower()

COMMAND_CATALOG: tuple[CommandSpec, ...] = (
    # --- basic -----------------------------------------------------------
    CommandSpec(
        "start", "Начало работы",
        "/start", "basic", ("user",), (),
        "Приветствие и главные кнопки. Привязка профиля: /start link_<код>.",
    ),
    CommandSpec(
        "menu", "Главный экран с кнопками",
        "/menu", "basic", ("user",), ("widget", "виджет", "виджеты"),
        "Главный экран: колонка, сегодня, дела, напоминания, работа, сервер, "
        "память и настройки.",
    ),
    CommandSpec(
        "music", "Пульт колонки",
        "/music [фраза для Алисы]", "basic", ("user",),
        ("speaker", "колонка", "музыка"),
        "Пульт колонки с кнопками. С текстом отправляет эту фразу Алисе: "
        "/music включи джаз.",
    ),
    CommandSpec(
        "weather", "Погода",
        "/weather [город]", "basic", ("user",), (),
        "Погода сейчас, по часам и на завтра. С названием запоминает город.",
    ),
    CommandSpec(
        "watch", "Фоновые проверки",
        "/watch [on|off|now]", "basic", ("user",), ("наблюдение",),
        "Ассистент сам проверяет почту, календарь и задачи и пишет, только когда "
        "нужно. /watch off выключает, /watch now проверяет сейчас.",
    ),
    CommandSpec(
        "goals", "Долгие цели",
        "/goals [add Название|show N|pause N|resume N|done N|cancel N|answer ШАГ текст]",
        "work", ("admin",), ("цели", "goal"),
        "Долгие цели, которые Matrix ведёт сам: план, шаги, вопросы и разрешения.",
    ),
    CommandSpec(
        "models", "Провайдеры и модели",
        "/models [list ПРОВАЙДЕР|set РОЛЬ провайдер/модель|providers|paid on|off]",
        "work", ("admin",), ("модели",),
        "Какая модель обслуживает какой процесс и кто из провайдеров готов.",
    ),
    CommandSpec(
        "autonomy", "Уровень самостоятельности",
        "/autonomy [off|observe|assist|act]", "work", ("admin",), ("автономность",),
        "Что Matrix делает без вас. /autonomy off останавливает всю фоновую работу.",
    ),
    CommandSpec(
        "nodes", "Подключённые устройства",
        "/nodes [pair|approve ИМЯ|allow ИМЯ действие|deny ИМЯ действие|remove ИМЯ|jobs]",
        "server", ("admin",), ("устройства",),
        "Другие ваши компьютеры, которыми Matrix может пользоваться.",
    ),
    CommandSpec(
        "ext", "Расширения",
        "/ext [show ИМЯ|enable ИМЯ|disable ИМЯ|check ИМЯ]", "server", ("admin",),
        ("расширения",), "Инструменты, источники событий и провайдеры из расширений.",
    ),
    CommandSpec(
        "matrix", "Управление Matrix",
        "/matrix [status|memory|events|usage|limits|history|help]", "server", ("admin",), (),
        "Состояние, память, события, расход, ограничения и история изменений.",
    ),
    CommandSpec(
        "help", "Справка по командам",
        "/help [команда]", "basic", ("user",), ("помощь",),
        "Показывает категории команд или подробную справку по одной команде.",
    ),
    CommandSpec(
        "ping", "Проверка живости",
        "/ping", "basic", ("user",), (),
        "Быстрый ответ «pong» с задержкой.",
    ),
    CommandSpec(
        "version", "Версия сборки",
        "/version", "basic", ("user",), (),
        "Версия Matrix Alice и время запуска.",
    ),
    # --- work ------------------------------------------------------------
    CommandSpec(
        "status", "Общий статус системы",
        "/status [full|server|work|jobs]", "work", ("user",), (),
        "Сводка: сервисы, OpenCode, Telegram, диск, память, работы, задачи.",
    ),
    CommandSpec(
        "sessions", "Работы и сессии OpenCode",
        "/sessions [refresh|<id>|save <имя>|load <имя>]", "work", ("user",), (),
        "Активные и недавние сессии: проект, агент, модель, статус, время, токены.",
    ),
    CommandSpec(
        "agent", "Агент OpenCode",
        "/agent [list [фильтр]|set <id>|reset]", "work", ("user",), (),
        "Показать или переключить агента OpenCode с проверкой по /api/agent.",
    ),
    CommandSpec(
        "model", "Модели агента и прямого пути",
        "/model [list [agent|direct] [провайдер]|set <provider/model[/variant]>|"
        "direct set <model[/effort]>|reset [agent|direct]|voice set ...|text set ...]",
        "work", ("user",), (),
        "Показать, проверить и переключить модель агента или прямого ответа.",
    ),
    CommandSpec(
        "context", "Диагностика контекста",
        "/context [session_id]", "work", ("user",), (),
        "Токены контекста, порог компакции, последние компакции и размер памяти.",
    ),
    CommandSpec(
        "compact", "Сжатие контекста сессии",
        "/compact [status|now]", "work", ("user",), (),
        "Статус компакции или ручной запуск сжатия активной сессии.",
    ),
    CommandSpec(
        "reset", "Сброс активной сессии",
        "/reset [confirm]", "work", ("user",), (),
        "Сбрасывает сессию OpenCode и историю прямых ответов, не трогая память.",
    ),
    CommandSpec(
        "new", "Новая сессия",
        "/new", "work", ("user",), (),
        "Создаёт новую сессию OpenCode при следующем запросе.",
    ),
    CommandSpec(
        "session", "Именованная сессия",
        "/session <имя|id>", "work", ("user",), (),
        "Переключается на сохранённую именованную сессию.",
    ),
    CommandSpec(
        "jobs", "Фоновые задачи",
        "/jobs [active|recent]", "work", ("user",), (),
        "Активные и недавние задачи из журнала jobs.",
    ),
    CommandSpec(
        "result", "Результат задачи",
        "/result <id>", "work", ("user",), (),
        "Показывает сохранённый результат задачи.",
    ),
    CommandSpec(
        "cancel", "Остановить текущую задачу",
        "/cancel", "work", ("user",), (),
        "Прерывает выполняющуюся задачу и сообщает статус.",
    ),
    CommandSpec(
        "ask", "Отправить текст ассистенту",
        "/ask <текст>", "work", ("user",), (),
        "Передаёт текст в обычный диалог, даже если он похож на команду.",
    ),
    # --- memory / notes / export ----------------------------------------
    CommandSpec(
        "memory", "Долгая память",
        "/memory [list|search <q>|add <факт>|forget <q>|clear]", "memory", ("user",), (),
        "Просмотр, поиск, добавление и удаление фактов памяти.",
    ),
    CommandSpec(
        "search", "Поиск по истории и заметкам",
        "/search <запрос>", "memory", ("user",), (),
        "Ищет по транскрипту диалога, фактам памяти и заметкам.",
    ),
    CommandSpec(
        "notes", "Заметки",
        "/notes [list|add <текст>|show <id>|edit <id> <текст>|del <id|текст>|clear]",
        "memory", ("user",), (),
        "Управление заметками пользователя.",
    ),
    CommandSpec(
        "export", "Экспорт данных файлом",
        "/export [dialogue|notes|all] [md|json|csv] [дней]", "memory", ("user",), (),
        "Экспортирует диалог, заметки и личные данные без секретов.",
    ),
    CommandSpec(
        "templates", "Шаблоны быстрых поручений",
        "/templates [list|run <имя>|add <имя> <текст>|del <имя>]", "memory", ("user",), (),
        "Готовые и пользовательские шаблоны задач.",
    ),
    # --- personal --------------------------------------------------------
    CommandSpec(
        "remind", "Напоминания",
        "/remind [list|add <текст>|done <id>|del <id|текст>|clear]", "personal", ("user",), (),
        "Управление напоминаниями с учётом часового пояса.",
    ),
    CommandSpec(
        "tasks", "Список дел",
        "/tasks [list|add <текст>|done <id|текст>|del <id|текст>|clear]", "personal", ("user",), (),
        "Управление задачами и делами.",
    ),
    CommandSpec(
        "calendar", "Календарь",
        "/calendar [today|tomorrow|week|add <текст>]", "personal", ("user",), (),
        "События на сегодня/завтра/неделю и добавление событий.",
    ),
    CommandSpec(
        "today", "Сводка на сегодня",
        "/today", "personal", ("user",), (),
        "Напоминания, задачи и события на сегодня.",
    ),
    CommandSpec(
        "digest", "Сводка дня",
        "/digest [morning|evening|preview]", "personal", ("user",), (),
        "Утренняя или вечерняя сводка: планы, работы, задачи, сервер.",
    ),
    # --- server ----------------------------------------------------------
    CommandSpec(
        "servers", "Сводка по серверам",
        "/servers [main|second]", "server", ("user",), (),
        "Метрики основного и второго сервера, сервисы и статус.",
    ),
    CommandSpec(
        "logs", "Последние строки логов",
        "/logs [service] [lines]", "server", ("admin",), (),
        "Безопасный хвост логов с редакцией секретов (admin/owner).",
    ),
    CommandSpec(
        "disk", "Диск",
        "/disk [data]", "server", ("user",), (),
        "Занято/свободно/процент по корню и рабочему каталогу.",
    ),
    CommandSpec(
        "uptime", "Аптайм и версия",
        "/uptime", "server", ("user",), (),
        "Аптайм процесса Matrix, хоста и последняя проверка здоровья.",
    ),
    CommandSpec(
        "alerts", "Алерты",
        "/alerts [status|mute <минут>|test]", "server", ("admin",), (),
        "Статус алертов, тихий режим и тестовое уведомление.",
    ),
    # --- settings --------------------------------------------------------
    CommandSpec(
        "settings", "Эффективные настройки",
        "/settings", "settings", ("user",), (),
        "Карточка настроек: агент, модели, стиль, поверхность, уведомления.",
    ),
    CommandSpec(
        "profile", "Профиль и привязка",
        "/profile", "settings", ("user",), (),
        "Роль, чат, профиль и статус связки Yandex↔Telegram.",
    ),
    CommandSpec(
        "style", "Стиль ответов",
        "/style short|normal|detailed", "settings", ("user",), (),
        "Кратко, обычно или подробно — для этого чата.",
    ),
    CommandSpec(
        "voice", "Голосовые ответы",
        "/voice on|off|auto", "settings", ("user",), (),
        "Включает или выключает голосовые ответы/распознавание.",
    ),
    CommandSpec(
        "notify", "Уведомления чата",
        "/notify on|off|status|quiet <HH:MM-HH:MM>|off quiet", "settings", ("user",), (),
        "Проактивные уведомления: напоминания, дайджест, алерты.",
    ),
    CommandSpec(
        "link", "Привязка профилей",
        "/link [код]", "settings", ("user",), (),
        "Связка Yandex и Telegram профилей.",
    ),
    CommandSpec(
        "unlink", "Отвязка профилей",
        "/unlink", "settings", ("user",), (),
        "Снимает связку профилей.",
    ),
    CommandSpec(
        "whoami", "Кто я для бота",
        "/whoami", "settings", ("user",), (),
        "Показывает chat_id, user_id, роль и канонический профиль.",
    ),
    # --- security --------------------------------------------------------
    CommandSpec(
        "audit", "Журнал команд и аудита",
        "/audit [limit]", "security", ("admin",), (),
        "Последние события аудита и журнала Telegram-команд.",
    ),
)

_BY_NAME = {spec.name: spec for spec in COMMAND_CATALOG}
_BY_ALIAS = {}
for _spec in COMMAND_CATALOG:
    for _alias in (_spec.name,) + _spec.aliases:
        _BY_ALIAS[_alias.casefold()] = _spec.name


def resolve_alias(name) -> str:
    """Resolve a command name or alias to its canonical name."""
    raw = str(name or "").strip().lstrip("/").casefold()
    return _BY_ALIAS.get(raw, raw)


def find_spec(name_or_command) -> CommandSpec | None:
    raw = str(name_or_command or "").strip().lstrip("/")
    if "@" in raw:
        raw = raw.split("@", 1)[0]
    canonical = resolve_alias(raw)
    return _BY_NAME.get(canonical)


def parse_command(text, bot_username: str = "") -> Command | None:
    """Parse a slash command, supporting ``/cmd@bot`` and arguments."""
    raw = str(text or "").strip()
    if not raw.startswith("/"):
        return None
    first, _, tail = raw.partition(" ")
    token = first.strip()
    match = _COMMAND_TOKEN_RE.match(token)
    if match is None:
        return None
    name = match.group(1).lower()
    target = (match.group(2) or "").strip()
    if target and bot_username and target.casefold() != bot_username.lstrip("@").casefold():
        return None
    raw_args = tail.strip()
    args = tuple(part for part in raw_args.split() if part)
    return Command(
        name=name,
        args=args,
        raw_args=raw_args,
        raw=raw,
        target_bot=target,
    )


# The short list behind Telegram's Menu button. Every other command still works.
MENU_COMMANDS: tuple[tuple[str, str, str], ...] = (
    ("menu", "Главный экран с кнопками", "Home screen with buttons"),
    ("music", "Пульт колонки", "Speaker remote"),
    ("weather", "Погода", "Weather"),
    ("today", "Что сегодня", "What's on today"),
    ("tasks", "Список дел", "To-do list"),
    ("remind", "Напоминания", "Reminders"),
    ("sessions", "Что сейчас выполняется", "What's running now"),
    ("status", "Состояние сервера", "Server health"),
    ("new", "Новый разговор", "Start a new chat"),
    ("watch", "Фоновые проверки", "Background checks"),
    ("settings", "Настройки и голос", "Settings and voice"),
    ("help", "Что я умею", "What I can do"),
)


def bot_commands(language: str = "ru") -> list[dict]:
    """Return the command list suitable for Bot API ``setMyCommands``."""
    return [
        {"command": name, "description": english if language == "en" else russian}
        for name, russian, english in MENU_COMMANDS
    ]


def help_text(topic: str = "", admin: bool = False, language: str = "ru") -> str:
    """What the bot can do, or the details of one command."""
    english = language == "en"
    everything = topic in ("all", "все")
    if topic and not everything:
        spec = find_spec(topic)
        if spec is None:
            if english:
                return f"There is no command “{topic}”. See /help."
            return f"Команда «{topic}» не найдена. Откройте /help для списка."
        lines = [
            f"/{spec.name}: {spec.description}.",
            f"{'Usage' if english else 'Использование'}: {spec.usage or '/' + spec.name}",
        ]
        if spec.aliases:
            lines.append(
                ("Also: " if english else "Алиасы: ")
                + ", ".join("/" + alias for alias in spec.aliases)
            )
        if "admin" in spec.roles:
            lines.append("Only for the owner." if english else "Только для владельца.")
        if spec.detailed and not english:
            lines += ["", spec.detailed]
        return "\n".join(lines)

    lines = [
        "<b>Matrix Alice</b>" if english else "<b>Команды Matrix Alice</b>",
        (
            "Just write or send a voice message: ask, remind, search, "
            "control the speaker, run work on the server."
            if english
            else "Просто напишите или скажите голосом: спросить, напомнить, "
            "найти, управлять колонкой, запустить работу на сервере."
        ),
        "",
    ]
    lines += [
        f"/{name}: {en if english else ru}" for name, ru, en in MENU_COMMANDS
    ]
    if everything:
        shown = {name for name, _ru, _en in MENU_COMMANDS} | {"start"}
        others = [
            "/" + spec.name
            for spec in COMMAND_CATALOG
            if spec.name not in shown and ("admin" not in spec.roles or admin)
        ]
        lines += ["", ("More: " if english else "Ещё: ") + " ".join(others)]
        lines.append(
            "Details: /help &lt;command&gt;" if english else "Подробнее: /help &lt;команда&gt;"
        )
    else:
        lines += ["", "All commands: /help all" if english else "Все команды: /help all"]
    return "\n".join(lines)
