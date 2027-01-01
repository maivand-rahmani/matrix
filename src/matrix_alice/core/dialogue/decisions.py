"""Jev structured-decision schema, acknowledgements and routing hints."""

from __future__ import annotations

import time

JEV_QUESTIONS = {
    "session_action": {
        "type": "choice",
        "instructions": "Should the assistant continue the current conversation/session or start a new one?",
        "criteria": {
            "continue": "The current utterance is a follow-up, clarification, or continuation of the previous topic",
            "new": "The current utterance is a new topic or explicitly resets the conversation",
        },
    },
    "intent": {
        "type": "choice",
        "instructions": "Classify the current utterance.",
        "criteria": {
            "task": "A request to do something or answer a question",
            "control": "A short control command like готово, отмена, выход, повтори, помощь",
            "smalltalk": "A greeting or casual remark",
        },
    },
    "route": {
        "type": "choice",
        "instructions": "Which resource is needed to answer?",
        "criteria": {
            "main_server": "The user asks about the main server where the assistant runs; plain «server» means this server",
            "second_server": "The user explicitly asks about the second/other server, or the old VPS",
            "web": "The user asks for fresh external information, news, weather, prices",
            "none": "No server or web access is needed; answer from general knowledge",
        },
    },
    "execution": {
        "type": "choice",
        "instructions": "How should this request be handled?",
        "criteria": {
            "direct": "A simple question, explanation, or casual remark that one language model can answer from general knowledge in a few spoken sentences, with no tools, servers, internet search, files, code, or actions",
            "agent": "A request to do, execute, check, change, create, send, or look up something, or anything needing servers, internet, files, code, tools, or a long detailed answer",
        },
    },
    "tier": {
        "type": "choice",
        "instructions": "How much model capability and thinking does this request need?",
        "criteria": {
            "quick": "Smalltalk, a simple fact, or a short status check that should be answered as fast as possible",
            "standard": "A normal task, explanation, lookup, or small code change needing balanced speed and quality",
            "deep": "Complex multi-step work: debugging, architecture, long analysis, tricky math, or large code changes",
        },
    },
    "ack": {
        "type": "choice",
        "instructions": "Choose the best short acknowledgement to say immediately while the agent works.",
        "criteria": {
            "ack_check": "A quick check or lookup that should be fast",
            "ack_think": "A question that needs a little thought",
            "ack_work": "A concrete task to execute",
            "ack_server": "Checking or working with a server",
            "ack_research": "Searching the internet for fresh information",
            "ack_long": "A complex or long task that will take a while",
            "ack_telegram": "The user explicitly asks to send something to Telegram",
            "ack_chat": "Casual conversation or a simple general question",
        },
    },
    "telegram": {
        "type": "noul",
        "instructions": "Would this request likely produce a long, detailed, technical, list-like, or code-heavy answer that is better also sent to Telegram, while the voice answer stays short?",
    },
    "risky": {
        "type": "noul",
        "instructions": "Does this request ask to delete, stop, restart, overwrite, or otherwise change important services or data?",
    },
}

ROUTE_HINTS = {
    "main_server": "Маршрутизация: задача относится к основному серверу (на нём ты работаешь).",
    "second_server": "Маршрутизация: задача относится ко второму серверу (второй VPS, доступ по SSH).",
    "web": "Маршрутизация: нужны свежие внешние данные, используй интернет-поиск.",
    "none": "Маршрутизация: серверы и интернет, скорее всего, не нужны; ответь из общих знаний.",
}

TELEGRAM_HINT_THRESHOLD = 0.7


def should_answer_directly(
    decision,
    *,
    risky_threshold=0.85,
    telegram_threshold=TELEGRAM_HINT_THRESHOLD,
):
    """Whether a request is a simple question safe for the direct LLM path."""
    if not decision:
        return False
    if decision.get("execution") != "direct":
        return False
    if decision.get("route") != "none":
        return False
    if decision.get("intent") == "control":
        return False
    if float(decision.get("risky") or 0.0) >= risky_threshold:
        return False
    if float(decision.get("telegram") or 0.0) >= telegram_threshold:
        return False
    return True

DEFAULT_ACKS = [
    "Принято, разбираюсь.",
    "Секунду, уже думаю над этим.",
    "Понял, берусь за задачу.",
    "Хорошо, сейчас посмотрю.",
    "Принял, запускаю обработку.",
]

ACK_OPTIONS = {
    "ack_check": [
        "Сейчас проверю. Отвечу, когда закончу.",
        "Секунду, проверяю. Вернусь с ответом.",
    ],
    "ack_think": [
        "Секунду, подумаю. Отвечу, когда закончу.",
        "Хорошо, есть над чем подумать. Вернусь с ответом.",
    ],
    "ack_work": [
        "Принято, берусь за задачу. Отвечу, когда закончу.",
        "Понял, начинаю. Вернусь с результатом.",
    ],
    "ack_server": [
        "Проверяю сервер. Это может занять немного времени.",
        "Сейчас посмотрю сервер и вернусь с результатом.",
        "Берусь за проверку сервера. Отвечу, когда закончу.",
    ],
    "ack_research": [
        "Поищу свежие данные. Это может занять немного времени.",
        "Сейчас посмотрю в интернете и вернусь с ответом.",
    ],
    "ack_long": [
        "Задача непростая. Займусь ей как следует и отвечу, когда будет результат.",
        "Это может занять время. Сделаю как следует и вернусь с ответом.",
    ],
    "ack_telegram": [
        "Сделаю и отправлю подробности в Telegram. Голосом скажу главное.",
        "Принято. Подробности пришлю в Telegram, голосом — коротко.",
    ],
    "ack_chat": [
        "Хорошо, сейчас отвечу.",
        "Секунду, отвечу.",
    ],
}


def pick_ack(decision, now_ms=None):
    """Pick the best short acknowledgement for the incoming request."""
    key = (decision or {}).get("ack")
    variants = ACK_OPTIONS.get(key) or DEFAULT_ACKS
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    ack = variants[now_ms % len(variants)]
    if not key:
        ack += " Отвечу голосом, когда закончу."
    return ack


def build_jev_state(text, st, send_context=True):
    """Build the state string sent to Jev."""
    if not send_context:
        return f"Текущая реплика пользователя: {text}"
    parts = [
        f"Режим: {'диалог' if st.dialog_mode else 'одноразовый'}.",
        f"Агент занят: {'да' if st.busy else 'нет'}.",
    ]
    if st.current_command:
        parts.append(f"Предыдущая задача: {st.current_command[:300]}")
    if st.last_answer:
        parts.append(f"Последний ответ: {st.last_answer[:300]}")
    parts.append(f"Текущая реплика пользователя: {text}")
    return "\n".join(parts)


def decision_hint(decision):
    """Turn a Jev decision into an extra instruction appended to the prompt."""
    if not decision:
        return ""
    parts = []
    route = decision.get("route")
    if route in ROUTE_HINTS:
        parts.append(ROUTE_HINTS[route])
    if decision.get("session_action") == "new":
        parts.append("Это новая тема; не опирайся на предыдущую задачу без необходимости.")
    if decision.get("telegram", 0.0) >= TELEGRAM_HINT_THRESHOLD:
        parts.append(
            "Похоже, подробный ответ лучше отправить в Telegram. "
            "Отправь подробности в Telegram и дай короткую голосовую суть."
        )
    return " ".join(parts)
