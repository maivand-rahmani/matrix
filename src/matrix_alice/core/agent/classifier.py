"""Heuristic Jev-compatible request classifier for Jev-unavailable fallback.

Pure lexical rules (no I/O).  The returned decision has the same shape as the
Jev client's decision dict plus ``_heuristic: True`` and ``ms: 0``.
"""

from __future__ import annotations

import re


def _rx(*patterns: str):
    return tuple(re.compile(pattern, re.IGNORECASE) for pattern in patterns)


def _matches(text: str, patterns) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def _has_any(text: str, markers) -> bool:
    return any(marker in text for marker in markers)


def _normalize(command: str) -> str:
    """Lowercase, replace ё→е, strip punctuation and collapse whitespace."""
    text = (command or "").lower().replace("ё", "е")
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _decision(*, intent, route, execution, tier, ack) -> dict:
    return {
        "session_action": "continue",
        "intent": intent,
        "route": route,
        "execution": execution,
        "tier": tier,
        "ack": ack,
        "telegram": 0.0,
        "risky": 0.0,
        "_heuristic": True,
        "ms": 0,
    }


_SMALLTALK_RE = _rx(
    r"\bпривет\b",
    r"\bздравствуй(?:те)?\b",
    r"\bдобрый день\b",
    r"\bдоброе утро\b",
    r"\bдобрый вечер\b",
    r"\bкак дела\b",
    r"\bспасибо\b",
    r"\bпока\b",
    r"\bок\b",
    r"\bok\b",
    r"\bхорошо\b",
    r"\bкто ты\b",
    r"\bчто ты умеешь\b",
)

_MAIN_SERVER_RE = _rx(
    r"\bосновн\w*\s+сервер",
    r"\bосновн",
    r"\bглавн",
    r"\bмейн",
    r"\bvps\b",
    r"\bэт(?:от|ом|им)\s+сервер",
    r"\bнаш\w*\s+сервер",
)

_SECOND_SERVER_RE = _rx(
    r"\bвтор(?:ой|ого|ом|ым|ому)\s+сервер",
    r"\bдруг(?:ой|ого|ом|им|ому)\s+сервер",
    r"\bсервер\w*\s+(?:в|на)\s+нидерланд",
    r"\bнидерланд",
    r"\bстарый\s+vps\b",
    r"\bold\s+vps\b",
)

_SERVER_GENERIC_RE = _rx(
    r"\bсервер",
    r"\bконтейнер",
    r"\bdocker\b",
    r"\bдиск",
    r"\bпамят",
    r"\bлог(?:и|ов|ам|ах)\b",
    r"\bssh\b",
    r"\bsystemctl\b",
    r"\bсервис",
    r"\bхост",
    r"\bаптайм",
    r"\bпроцесс",
    r"\bпорт(?:ы|а|у|ов|ам|ах)?\b",
    r"\bсет(?:ь|и|ей|ях|ям|ев)",
    r"\bб[эе]кап",
)

_WEB_RE = _rx(
    r"\bпогод",
    r"\bновост",
    r"\bкурс(?:а|ы|у|ов|ах)?\b",
    r"\bцен[аыуе]\b",
    r"\bпробк",
    r"\bчто происходит\b",
    r"\bсвежие данные\b",
    r"\bнайди в интернете\b",
    r"\bпогугли\b",
    r"\bпоищи в интернете\b",
)

_ACTION_RE = _rx(
    r"\bпровер(?:ь|ите|ить|яй|яйте)\b",
    r"\bсдела(?:й|йте|ть)\b",
    r"\bзапуст(?:и|ите|ить)\b",
    r"\bвыполн(?:и|ите|ить)\b",
    r"\bотправ(?:ь|ите|ить)\b",
    r"\bсозда(?:й|йте|ть)\b",
    r"\bнапиш(?:и|ите|ет|ем)\b",
    r"\bустанов(?:и|ите|ить)\b",
    r"\bнастро(?:й|йте|ить)\b",
    r"\bсконвертируй(?:те)?\b",
    r"\bразбер(?:и|ите)\b",
    r"\bисправ(?:ь|ите|ить)\b",
    r"\bпочин(?:и|ите|ить)\b",
    r"\bобнов(?:и|ите|ить)\b",
    r"\bудал(?:и|ите|ить|яй|яйте)\b",
    r"\bочист(?:и|ите|ить)\b",
    r"\bпосчитай(?:те)?\b",
    r"\bпосчитать\b",
    # Content markers: mentions of files/code/tools imply agent work.
    r"\btelegram\b",
    r"\bтелеграм",
    r"\bфайл",
    r"\bкод(?:а|у|ом|е|ы|ов|ах)?\b",
    r"\bскрипт",
    r"\bрепозитор",
    r"\bпроект",
    r"\bлог(?:и|ов|ам|ах)?\b",
)

_QUESTION_RE = _rx(
    r"\bпочему\b",
    r"\bзачем\b",
    r"\bкак\b",
    r"\bчто такое\b",
    r"\bкто такой\b",
    r"\bобъясни(?:те)?\b",
    r"\bрасскажи(?:те)?\b",
    r"\bсколько будет\b",
    r"\bчем отличается\b",
    r"\bдокажи(?:те)?\b",
    r"\bвыведи(?:те)?\b",
)

_SERVER_DEEP_MARKERS = ("сложн", "отлад", "архитектур", "исследов")
_ACTION_DEEP_MARKERS = (
    "сложн",
    "отлад",
    "архитектур",
    "многошаг",
    "подробный анализ",
    "сложный скрипт",
)
_QUESTION_DEEP_MARKERS = ("сложн", "подробно разбери", "докажи", "выведи")


def heuristic_decision(command: str) -> dict:
    """Classify a user utterance without calling Jev."""
    raw = (command or "").lower().replace("ё", "е").strip()
    text = _normalize(raw)

    main_server = _matches(text, _MAIN_SERVER_RE)
    second_server = _matches(text, _SECOND_SERVER_RE)
    generic_server = _matches(text, _SERVER_GENERIC_RE)
    web = _matches(text, _WEB_RE)
    action = _matches(text, _ACTION_RE)

    # Greetings/smalltalk win only when the utterance carries no task signal.
    if _matches(text, _SMALLTALK_RE) and not (
        main_server or second_server or generic_server or web or action
    ):
        return _decision(
            intent="smalltalk",
            route="none",
            execution="direct",
            tier="quick",
            ack="ack_chat",
        )

    if main_server or second_server or generic_server:
        route = "second_server" if second_server else "main_server"
        tier = (
            "deep"
            if _has_any(text, _SERVER_DEEP_MARKERS)
            else "standard"
        )
        return _decision(
            intent="task",
            route=route,
            execution="agent",
            tier=tier,
            ack="ack_server",
        )

    if web:
        return _decision(
            intent="task",
            route="web",
            execution="agent",
            tier="standard",
            ack="ack_research",
        )

    if action:
        tier = (
            "deep" if _has_any(text, _ACTION_DEEP_MARKERS) else "standard"
        )
        return _decision(
            intent="task",
            route="none",
            execution="agent",
            tier=tier,
            ack="ack_work",
        )

    if _matches(text, _QUESTION_RE) or raw.rstrip().endswith("?"):
        tier = (
            "deep" if _has_any(text, _QUESTION_DEEP_MARKERS) else "standard"
        )
        return _decision(
            intent="task",
            route="none",
            execution="direct",
            tier=tier,
            ack="ack_chat",
        )

    return _decision(
        intent="task",
        route="none",
        execution="agent",
        tier="standard",
        ack="ack_work",
    )
