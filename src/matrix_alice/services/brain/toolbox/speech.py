"""Talking to the user while working, and the speaker at home."""

from __future__ import annotations

from ....core.brain.tools import ACCESS_WRITE, Tool, choice_param, text_param
from ....core.text import clean_for_tts

STATION_COMMAND_LIMIT = 100


def build(deps) -> list:
    telegram = deps.telegram if getattr(deps.telegram, "available", False) else None
    station = deps.delivery if getattr(deps.yandex, "available", False) else None
    places = ["here"]
    if telegram is not None:
        places.append("telegram")
    if station is not None:
        places.append("speaker")

    def say(context, arguments):
        text = str(arguments["text"])
        place = str(arguments.get("to") or "here")
        if place == "telegram" and telegram is not None:
            sent = telegram.send(context.user_id, text)
        elif place == "speaker" and station is not None:
            sent = station.tts(clean_for_tts(text))
        else:
            sent = context.say(text)
        return "Сказано." if sent else "Не получилось сказать; продолжай без этого."

    def station_command(context, arguments):
        command = " ".join(str(arguments["command"]).split())
        if len(command) > STATION_COMMAND_LIMIT:
            return f"Команда длиннее {STATION_COMMAND_LIMIT} символов, сократи."
        if not station.command(command):
            return "Команду отправить не получилось: колонка недоступна."
        return (
            f"Команда «{command}» отправлена на колонку. Колонка не сообщает, "
            "выполнила ли она её: говори «отправила», не утверждай, что уже "
            "играет или включено, и не придумывай, что именно играет."
        )

    tools = [
        Tool(
            name="say",
            description=(
                "Сразу сказать пользователю что-то и продолжить работу: что ты "
                "делаешь, что уже нашла. Также отправить текст или код в telegram "
                "или произнести на колонке (speaker). Не для окончательного ответа."
            ),
            parameters={
                "text": text_param("Что сказать"),
                "to": choice_param("Куда; по умолчанию туда, откуда спросили", *places),
            },
            required=("text",),
            run=say,
        )
    ]
    def offer_choices(context, arguments) -> str:
        if context.channel != "telegram":
            return "Здесь нет кнопок: спроси словами."
        labels = []
        for part in str(arguments.get("options") or "").split("|"):
            label = " ".join(part.split())
            # A button carries its label back, and Telegram gives it 64 bytes.
            if label and label not in labels and len(f"sayu:{label}".encode()) <= 64:
                labels.append(label)
        if not 2 <= len(labels) <= 4:
            return "Нужно от 2 до 4 коротких вариантов через |, до 25 букв каждый."
        context.extra["choices"] = labels
        return "Кнопки появятся под твоим ответом. Задай вопрос в ответе."

    tools.append(
        Tool(
            name="offer_choices",
            description=(
                "Показать под ответом кнопки с вариантами, когда спрашиваешь "
                "пользователя. Нажатие приходит как его сообщение."
            ),
            parameters={"options": text_param("2–4 коротких варианта через |")},
            required=("options",),
            run=offer_choices,
        )
    )
    if station is not None:
        tools.append(
            Tool(
                name="station_command",
                description=(
                    "Отдать команду Алисе, как будто её произнесли: музыка, "
                    "громкость, свет и другие устройства умного дома."
                ),
                parameters={"command": text_param("Команда по-русски, до 100 символов")},
                required=("command",),
                run=station_command,
                access=ACCESS_WRITE,
                status="Командую колонкой",
                status_en="Sending to the speaker",
            )
        )
    return tools
