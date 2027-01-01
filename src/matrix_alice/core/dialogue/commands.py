"""Voice control vocabulary and command normalization."""

from __future__ import annotations

import re

CONTROL_CANCEL = {
    "отмена", "стоп", "отмени", "отмени задачу", "прерви", "хватит", "отбой",
    "не надо", "не выполняй", "отменить",
}
CONTROL_RESET = {
    "сброс", "новый разговор", "забудь", "новый чат", "начать заново",
    "чистый лист",
}
CONTROL_REPEAT = {
    "повтори", "еще раз", "ещё раз", "повтори ответ", "что ты сказал",
}
CONTROL_HELP = {"помощь", "что ты умеешь", "help", "команды", "что умеешь"}
CONTROL_PULL = {
    "готово", "ответ", "ответь", "дальше", "результат", "ну что", "что там",
    "есть результат", "есть ответ", "как там", "статус", "прогресс",
    "скажи ответ", "озвучь", "озвучь ответ", "что по задаче",
}
CONTROL_CONFIRM = {
    "подтверждаю", "подтверждаю выполнение", "подтверждаю действие",
    "да подтверждаю", "выполняй", "да выполняй", "делай", "подтвердить",
}
CONTROL_CONTINUE = {"продолжай", "продолжить", "продолжение", "слушаю"}
CONTROL_DECLINE = {"нет", "не подтверждаю"}
ACTIVATION_PREFIXES = (
    "скажи ии агенту ", "скажи и агенту ", "скажи ии агент ", "скажи и агент ",
    "спроси ии агента ", "спроси и агента ", "спроси ии агент ", "спроси и агент ",
    "попроси ии агента ", "попроси и агента ", "попроси ии агент ", "попроси и агент ",
    "узнай у ии агента ", "узнай у и агента ",
)
CONTROL_CLOSE = {
    "закончить", "закончи", "завершить", "выход", "выйти", "пока",
    "до свидания", "закрой", "закрыть", "хватит на сегодня",
    "спасибо", "благодарю", "это всё", "всё спасибо", "спасибо это всё",
    "все спасибо", "спасибо все",
}
CONTROL_MODE_DIALOG = {
    "режим диалога", "давай поговорим", "диалог", "разговорный режим",
    "не озвучивай", "без озвучки", "поговорим",
}
CONTROL_MODE_PUSH = {
    "обычный режим", "озвучивай", "с озвучкой", "автоозвучка", "пуш режим",
}


def normalize_command(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace and normalize ё."""
    text = text.lower().replace("ё", "е")
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


ACTIVATION_VERBS = ("скажи", "спроси", "попроси", "узнай у")


def strip_activation(text: str, names: str = "") -> str:
    """Remove a leading activation phrase while preserving the command casing.

    ``names`` are the user's own names for the skill, comma separated.
    """
    low = text.lower().replace("ё", "е")
    wanted = str(names or "").lower().replace("ё", "е").split(",")
    own = [
        f"{verb} {name.strip()} "
        for name in wanted
        if name.strip()
        for verb in ACTIVATION_VERBS
    ]
    for prefix in (*sorted(own, key=len, reverse=True), *ACTIVATION_PREFIXES):
        if low.startswith(prefix):
            return text[len(prefix):].strip()
    return text
