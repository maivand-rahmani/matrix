"""Conservative local guard for speculative direct model calls.

The guard only avoids wasting a model call on obviously action-oriented
requests.  It is NEVER a safety or routing authority: Jev still decides
whether a speculative answer may be used and delivered.
"""

from __future__ import annotations

import re

_SHORT_WORDS_RE = re.compile(
    r"(?iu)\b(?:ssh|ip|git|docker|systemctl|caddy|opencode|telegram|api|vps|cpu|ram|json|http)\b"
)

_SKIP_STEMS = (
    # actions and commands
    "провер",
    "посмотр",
    "покаж",
    "найд",
    "поищ",
    "узна",
    "скача",
    "скач",
    "установ",
    "обнов",
    "перезапуст",
    "запуст",
    "останов",
    "выключ",
    "включ",
    "отключ",
    "удал",
    "созда",
    "напиш",
    "напис",
    "отправ",
    "пришл",
    "скин",
    "сдела",
    "выполн",
    "исправ",
    "почин",
    "настро",
    "помен",
    "измен",
    "добав",
    "сохран",
    "прочита",
    "откр",
    "закр",
    "подключ",
    "зайд",
    "перезагруз",
    "сброс",
    "очист",
    "слома",
    "испорт",
    "формат",
    # infrastructure, web and fresh data
    "сервер",
    "контейнер",
    "докер",
    "логи",
    "диск",
    "памят",
    "процесс",
    "сервис",
    "телеграм",
    "телег",
    "погод",
    "новост",
    "курс",
    "акци",
    "расписан",
    "пробк",
    "вчера",
    "сегодня",
    "завтра",
    "свеж",
    "интернет",
    "сайт",
    "ссылк",
    "файл",
    "папк",
    "репозитор",
    "скрипт",
    "программ",
    "ошибк",
    "порт",
    "хост",
    "второй сервер",
    "другой сервер",
    "нидерланд",
)


def should_speculate_direct(command: str) -> bool:
    """Whether a request is cheap enough to pre-start a direct model call."""
    text = (command or "").strip().lower()
    if not text or len(text) > 500:
        return False
    if _SHORT_WORDS_RE.search(text):
        return False
    return not any(stem in text for stem in _SKIP_STEMS)
