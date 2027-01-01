"""The user's mail (read only) and calendar."""

from __future__ import annotations

from datetime import datetime, timedelta

from ....core.brain.tools import (
    ACCESS_WRITE,
    Tool,
    bool_param,
    int_param,
    text_param,
)
from ....core.preferences.model import timezone_from_name
from ....integrations.weather.open_meteo import summary

MAX_DAYS = 62
MAX_EVENTS = 50


def _zone(deps, user_id: str):
    name = ""
    resolve = getattr(deps.personal, "tz_name_for", None)
    if callable(resolve):
        name = resolve(user_id)
    return timezone_from_name(name or deps.settings.user_timezone)


def _when(event, tz) -> str:
    start = event.start.astimezone(tz)
    if event.all_day:
        return f"{event.start:%d.%m, %a}, весь день"
    end = f"–{event.end.astimezone(tz):%H:%M}" if event.end else ""
    return f"{start:%d.%m %H:%M}{end}"


def _calendar_tools(deps) -> list:
    calendar = deps.calendar

    def events(context, arguments):
        tz = _zone(deps, context.user_id)
        day = str(arguments.get("date") or "").strip()
        try:
            start = (
                datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=tz)
                if day
                else datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
            )
        except ValueError:
            return "Дата должна быть в виде ГГГГ-ММ-ДД."
        days = max(1, min(int(arguments.get("days") or 1), MAX_DAYS))
        found = calendar.events(start, start + timedelta(days=days))
        if not found:
            return "Событий нет."
        lines = []
        for event in found[:MAX_EVENTS]:
            place = f" ({event.place})" if event.place else ""
            repeat = " [повторяется]" if event.repeats else ""
            lines.append(f"{_when(event, tz)}: {event.title}{place}{repeat}")
        return "\n".join(lines)

    def add(context, arguments):
        tz = _zone(deps, context.user_id)
        try:
            start = datetime.strptime(
                str(arguments["start"]).strip(), "%Y-%m-%d %H:%M"
            ).replace(tzinfo=tz)
        except ValueError:
            return "Начало должно быть в виде ГГГГ-ММ-ДД ЧЧ:ММ."
        title = " ".join(str(arguments["title"]).split())
        if not title:
            return "Нужно название."
        minutes = max(5, min(int(arguments.get("minutes") or 60), 24 * 60))
        calendar.add(title, start, minutes, str(arguments.get("place") or "").strip())
        return f"Добавлено в календарь: {title}, {start:%d.%m %H:%M}."

    return [
        Tool(
            name="calendar_events",
            description="События из календаря пользователя, начиная с даты.",
            parameters={
                "date": text_param("ГГГГ-ММ-ДД; пусто: сегодня"),
                "days": int_param("Сколько дней; по умолчанию 1"),
            },
            run=events,
            untrusted=True,  # invitations are written by other people
            status="Смотрю календарь",
            status_en="Checking the calendar",
        ),
        Tool(
            name="add_event",
            description="Добавить событие в календарь. Гостей не приглашает.",
            parameters={
                "title": text_param("Название"),
                "start": text_param("Начало: ГГГГ-ММ-ДД ЧЧ:ММ, местное время"),
                "minutes": int_param("Длительность в минутах; по умолчанию 60"),
                "place": text_param("Место"),
            },
            required=("title", "start"),
            run=add,
            access=ACCESS_WRITE,
            status="Добавляю в календарь",
            status_en="Adding to the calendar",
        ),
    ]


def _mail_tools(deps) -> list:
    mailbox = deps.mailbox

    def letters(context, arguments):
        found = mailbox.list(
            query=str(arguments.get("query") or ""),
            unread=bool(arguments.get("unread")),
            limit=int(arguments.get("limit") or 10),
        )
        if not found:
            return "Писем нет."
        return "\n".join(
            f"[{item['id']}] {item['date']} | {item['sender']} | {item['subject']}"
            for item in found
        )

    def letter(context, arguments):
        found = mailbox.read(arguments["id"])
        if not found:
            return "Такого письма нет."
        return (
            f"От: {found['sender']}\nТема: {found['subject']}\n"
            f"Дата: {found['date']}\n\n{found['body']}"
        )

    return [
        Tool(
            name="mail_list",
            description="Письма во входящих: отправитель, тема, номер. Только чтение.",
            parameters={
                "query": text_param("Искать по тексту; пусто: все"),
                "unread": bool_param("Только непрочитанные"),
                "limit": int_param("Сколько писем; по умолчанию 10"),
            },
            run=letters,
            untrusted=True,
            status="Смотрю почту",
            status_en="Checking your mail",
        ),
        Tool(
            name="mail_read",
            description="Прочитать одно письмо по номеру из mail_list.",
            parameters={"id": text_param("Номер письма")},
            required=("id",),
            run=letter,
            untrusted=True,
            status="Читаю письмо",
            status_en="Reading the email",
        ),
    ]


def _weather_tools(deps) -> list:
    client = deps.weather

    def weather(context, arguments):
        home = getattr(client, "home_of", None)
        home = home(context.user_id) if callable(home) else ""
        city = " ".join(str(arguments.get("city") or "").split()) or home
        if not city:
            return "Неизвестно, какой город. Спроси пользователя."
        found = client.forecast(city, "ru")
        if found is None:
            return f"Не получилось узнать погоду для «{city}»."
        # The chat's weather card only fits the city it shows.
        context.extra["weather_widget"] = city.casefold() == home.casefold()
        return summary(found, "ru")

    return [
        Tool(
            name="weather",
            description=(
                "Погода сейчас, по часам и на завтра. Без city берётся город "
                "пользователя."
            ),
            parameters={"city": text_param("Город, если спросили не про свой")},
            run=weather,
        )
    ]


def build(deps) -> list:
    tools = []
    if getattr(deps.calendar, "available", False):
        tools += _calendar_tools(deps)
    if getattr(deps.mailbox, "available", False):
        tools += _mail_tools(deps)
    if deps.weather is not None:
        tools += _weather_tools(deps)
    return tools
