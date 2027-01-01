"""Pure long-term memory helpers: data structures, profile extraction, text.

Nothing here touches SQLite, network or services so the logic can be reasoned
about and tested in isolation.  All user-facing phrases are in Russian.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

FACT_MAX_CHARS = 200
SUMMARY_MAX_CHARS = 300
SNIPPET_MAX_CHARS = 160

CONTEXT_HEADER = "Долгосрочная память (используй только если уместно):"
SUMMARIES_PREFIX = "Краткое содержание прошлых разговоров: "


@dataclass
class MemoryFact:
    """One remembered fact/profile entry about a user."""

    id: int = 0
    user_id: str = ""
    kind: str = "fact"
    content: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    importance: float = 1.0
    expires_at: str | None = None
    last_used_at: float = 0.0
    use_count: int = 0
    source: str = ""


@dataclass
class TranscriptEntry:
    """One stored utterance from a user or the assistant."""

    id: int = 0
    user_id: str = ""
    role: str = ""
    content: str = ""
    transport: str = "yandex"
    ts: float = 0.0


@dataclass
class ConversationSummary:
    """A short summary of past conversation turns."""

    id: int = 0
    user_id: str = ""
    content: str = ""
    created_at: float = 0.0
    from_transcript_id: int = 0
    to_transcript_id: int = 0
    message_count: int = 0


# Cut an over-eager capture when the user keeps talking after the fact, e.g.
# "зови меня Иван и я живу в Москве" should only capture "Иван".
_TAIL_RE = re.compile(
    r"\s+(?:и|а|но)\s+(?:я|мы|он|она|они|это|работаю|живу|учусь|"
    r"занимаюсь|люблю|хочу|планирую)\b.*$",
    re.IGNORECASE,
)

_PROFILE_PATTERNS = (
    ("name", re.compile(r"\bменя\s+зовут\s+([^.,!?;:\n]+)", re.IGNORECASE)),
    (
        "name",
        re.compile(r"\bзов(?:и|ите)\s+меня\s+([^.,!?;:\n]+)", re.IGNORECASE),
    ),
    (
        "name",
        re.compile(r"\bназывай(?:те)?\s+меня\s+([^.,!?;:\n]+)", re.IGNORECASE),
    ),
    (
        "project",
        re.compile(
            r"\bмой\s+проект(?:\s*[-—:]\s*|\s+)([^.,!?;:\n]+)",
            re.IGNORECASE,
        ),
    ),
    (
        "project",
        re.compile(
            r"\b(?:я\s+)?работаю\s+над\s+([^.,!?;:\n]+)", re.IGNORECASE
        ),
    ),
    (
        "city",
        re.compile(r"\b(?:я\s+)?живу\s+в\s+([^.,!?;:\n]+)", re.IGNORECASE),
    ),
    (
        "city",
        re.compile(
            r"\bмой\s+город(?:\s*[-—:]\s*|\s+)([^.,!?;:\n]+)",
            re.IGNORECASE,
        ),
    ),
    (
        "work",
        re.compile(
            r"\b(?:я\s+)?работаю\s+(?!над\b)([^.,!?;:\n]+)",
            re.IGNORECASE,
        ),
    ),
    (
        "study",
        re.compile(
            r"\b(?:я\s+)?учусь\s+(?:в|на)\s+([^.,!?;:\n]+)",
            re.IGNORECASE,
        ),
    ),
    (
        "age",
        re.compile(
            r"\bмне\s+(\d{1,3})\s+(?:год|года|лет)\b",
            re.IGNORECASE,
        ),
    ),
)

_PROFILE_LABELS = {
    "name": "Пользователь: имя {value}",
    "project": "Проект пользователя: {value}",
    "city": "Город пользователя: {value}",
    "work": "Работа пользователя: {value}",
    "study": "Учёба пользователя: {value}",
    "age": "Возраст пользователя: {value} лет",
}

_TRAILING_CONJUNCTION_RE = re.compile(
    r"\s+(?:и|а|но|или)$", re.IGNORECASE
)
_LEADING_POLITE_RE = re.compile(r"^(?:просто|пожалуйста)\s+", re.IGNORECASE)
_LEADING_PROJECT_RE = re.compile(r"^проект(?:ом|а|е)?\s+", re.IGNORECASE)
_LEADING_CITY_RE = re.compile(r"^городе\s+", re.IGNORECASE)


def _clean_capture(raw: str, max_words: int = 5, max_chars: int = 60) -> str:
    """Normalize a regex capture and keep it short and conservative."""
    text = _TAIL_RE.sub("", raw or "")
    text = " ".join(text.split())
    text = text.strip("\"'«»„“”")
    text = text.strip(" -—:")
    text = _TRAILING_CONJUNCTION_RE.sub("", text).strip()
    if not text:
        return ""
    words = text.split()
    if len(words) > max_words:
        words = words[:max_words]
    text = " ".join(words)
    if len(text) > max_chars:
        text = text[:max_chars].rstrip()
    return text


def auto_profile_facts(text: str) -> list[str]:
    """Extract explicit profile statements from Russian user text.

    Only clear first-person statements such as "меня зовут X" or
    "я живу в X" are captured.  Returns a stable normalized fact string per
    statement, or an empty list when nothing is recognized.
    """
    source = str(text or "")
    if not source.strip():
        return []

    facts: list[str] = []
    seen: set[str] = set()
    for label, pattern in _PROFILE_PATTERNS:
        for match in pattern.finditer(source):
            value = _clean_capture(match.group(1))
            if label == "name":
                value = _LEADING_POLITE_RE.sub("", value).strip()
            elif label == "project":
                value = _LEADING_PROJECT_RE.sub("", value).strip()
            elif label == "city":
                value = _LEADING_CITY_RE.sub("", value).strip()
            elif label == "age":
                value = value.strip()
            if not value or len(value) < 2:
                continue
            lowered = value.lower()
            if lowered.startswith("не ") or lowered.startswith("ни "):
                continue
            fact = _PROFILE_LABELS[label].format(value=value)
            if fact not in seen:
                seen.add(fact)
                facts.append(fact)
    return facts


def _clip(text, limit: int) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[:limit].rstrip() + "…"


def format_context(facts, summaries, matched, limit: int, max_chars=None) -> str:
    """Build a compact Russian memory block for the system prompt.

    At most ``limit`` entries across facts and summaries are included.  Each
    fact/summary/snippet is trimmed to a safe length.  When ``max_chars`` is
    provided the assembled block is kept within that character budget.
    Returns an empty string when there is nothing useful to inject.
    """
    try:
        max_entries = int(limit)
    except (TypeError, ValueError):
        max_entries = 0
    if max_entries <= 0:
        return ""

    budget = None
    if max_chars is not None:
        try:
            budget = int(max_chars)
        except (TypeError, ValueError):
            budget = 0
        if budget <= 0:
            return ""
        if len(CONTEXT_HEADER) > budget:
            return ""

    used_chars = len(CONTEXT_HEADER)

    def _can_add(extra: int) -> bool:
        return budget is None or used_chars + extra <= budget

    fact_lines: list[str] = []
    summary_lines: list[str] = []
    used = 0

    for item in facts or []:
        if used >= max_entries:
            break
        content = _clip((item or {}).get("content", ""), FACT_MAX_CHARS)
        if not content:
            continue
        line = f"- {content}"
        added = 1 + len(line)
        if not _can_add(added):
            continue
        fact_lines.append(line)
        used += 1
        used_chars += added

    for item in summaries or []:
        if used >= max_entries:
            break
        content = _clip((item or {}).get("content", ""), SUMMARY_MAX_CHARS)
        if not content:
            continue
        if summary_lines:
            added = 1 + len(content)
        else:
            added = 1 + len(SUMMARIES_PREFIX) + len(content)
        if not _can_add(added):
            continue
        summary_lines.append(content)
        used += 1
        used_chars += added

    matched_lines: list[str] = []
    for item in list(matched or [])[:2]:
        content = _clip((item or {}).get("content", ""), SNIPPET_MAX_CHARS)
        if not content:
            continue
        role = "Пользователь" if (item or {}).get("role") == "user" else "Ассистент"
        line = f"- {role}: {content}"
        if matched_lines:
            added = 1 + len(line)
        else:
            added = 1 + len("Похожие фразы из прошлых разговоров:") + 1 + len(line)
        if not _can_add(added):
            continue
        matched_lines.append(line)
        used_chars += added

    if not (fact_lines or summary_lines or matched_lines):
        return ""

    lines = [CONTEXT_HEADER]
    lines.extend(fact_lines)
    if summary_lines:
        lines.append(SUMMARIES_PREFIX + " ".join(summary_lines))
    if matched_lines:
        lines.append("Похожие фразы из прошлых разговоров:")
        lines.extend(matched_lines)
    return "\n".join(lines)


def extractive_summary(entries, max_sentences: int = 3) -> str:
    """Simple fallback summary built from recent user turns.

    Used when no LLM summarizer is available or it fails.  Assistant turns are
    ignored; only the last ``max_sentences`` non-empty user utterances are kept.
    """
    try:
        cap = int(max_sentences)
    except (TypeError, ValueError):
        cap = 3
    if cap <= 0:
        return ""

    user_texts: list[str] = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("role") != "user":
            continue
        text = " ".join(str(entry.get("content") or "").split())
        if text:
            user_texts.append(text)

    if not user_texts:
        return ""

    parts: list[str] = []
    for text in user_texts[-cap:]:
        snippet = _clip(text, 160)
        if not snippet:
            continue
        if snippet[-1] not in ".!?…":
            snippet += "."
        parts.append(snippet)

    if not parts:
        return ""
    return _clip("Пользователь говорил: " + " ".join(parts), 600)
