"""Pure hybrid relevance scoring for long-term memory entries.

This module intentionally contains no I/O imports so retrieval behaviour can be
reasoned about and unit-tested in isolation.  Scoring combines lexical overlap
(Cyrillic + Latin tokens, lowercased, stopwords removed), recency decay,
importance and usage/access history.  All ordering is deterministic.
"""

from __future__ import annotations

import math
import re
import time
from datetime import datetime, timezone

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)

_STOPWORDS = frozenset(
    {
        # Russian
        "а",
        "без",
        "более",
        "будет",
        "будто",
        "бы",
        "был",
        "была",
        "были",
        "было",
        "быть",
        "в",
        "вам",
        "вас",
        "ведь",
        "весь",
        "вдруг",
        "во",
        "вот",
        "впрочем",
        "все",
        "всегда",
        "всего",
        "всех",
        "всю",
        "вы",
        "где",
        "да",
        "даже",
        "два",
        "для",
        "до",
        "другой",
        "его",
        "едва",
        "ее",
        "ей",
        "ему",
        "если",
        "есть",
        "еще",
        "ж",
        "же",
        "за",
        "зачем",
        "здесь",
        "и",
        "из",
        "или",
        "им",
        "иногда",
        "их",
        "к",
        "как",
        "какая",
        "какой",
        "когда",
        "конечно",
        "который",
        "которая",
        "которое",
        "которые",
        "которых",
        "которым",
        "которой",
        "кто",
        "куда",
        "ли",
        "лучше",
        "между",
        "меня",
        "мне",
        "много",
        "мой",
        "моя",
        "может",
        "можно",
        "мы",
        "на",
        "надо",
        "над",
        "наконец",
        "нас",
        "не",
        "него",
        "нее",
        "ней",
        "нельзя",
        "нет",
        "ни",
        "нибудь",
        "никогда",
        "ним",
        "них",
        "ничего",
        "но",
        "ну",
        "о",
        "об",
        "один",
        "он",
        "она",
        "они",
        "опять",
        "от",
        "перед",
        "по",
        "под",
        "после",
        "потом",
        "потому",
        "почти",
        "при",
        "про",
        "раз",
        "разве",
        "с",
        "сам",
        "себе",
        "себя",
        "сейчас",
        "сказала",
        "со",
        "совсем",
        "так",
        "такой",
        "там",
        "тебя",
        "тем",
        "теперь",
        "то",
        "тогда",
        "того",
        "тоже",
        "той",
        "только",
        "том",
        "тот",
        "три",
        "тут",
        "ты",
        "у",
        "уже",
        "хорошо",
        "хоть",
        "чего",
        "чем",
        "через",
        "что",
        "чтоб",
        "чтобы",
        "чуть",
        "эта",
        "эти",
        "этим",
        "этих",
        "это",
        "этого",
        "этой",
        "этом",
        "этот",
        "эту",
        "я",
        # English
        "a",
        "about",
        "again",
        "all",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
        "both",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "each",
        "else",
        "few",
        "for",
        "from",
        "had",
        "has",
        "have",
        "he",
        "her",
        "here",
        "him",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "just",
        "me",
        "more",
        "most",
        "my",
        "no",
        "not",
        "of",
        "on",
        "only",
        "or",
        "other",
        "our",
        "out",
        "over",
        "own",
        "same",
        "she",
        "should",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "too",
        "under",
        "us",
        "very",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "would",
        "yes",
        "you",
        "your",
    }
)


STOPWORDS = _STOPWORDS


def _get(entry, key, default=None):
    if isinstance(entry, dict):
        return entry.get(key, default)
    return getattr(entry, key, default)


def _safe_float(value, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return number


def tokenize(text) -> list[str]:
    """Normalize text into lowercase content tokens without stopwords."""
    if text is None:
        return []
    source = str(text).lower().replace("ё", "е")
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(source):
        if len(raw) < 2 and not raw.isdigit():
            continue
        if raw in _STOPWORDS:
            continue
        tokens.append(raw)
    return tokens


def _tokens_match(left: str, right: str) -> bool:
    if left == right:
        return True
    if len(left) >= 3 and len(right) >= 3:
        width = min(4, len(left), len(right))
        return left[:width] == right[:width]
    return False


def lexical_overlap(query, text) -> float:
    """Fraction of unique query tokens matched by the text (0.0..1.0)."""
    query_tokens = (
        list(query)
        if isinstance(query, (list, tuple, set, frozenset))
        else tokenize(query)
    )
    text_tokens = (
        list(text)
        if isinstance(text, (list, tuple, set, frozenset))
        else tokenize(text)
    )
    if not query_tokens or not text_tokens:
        return 0.0

    query_unique: list[str] = []
    seen_query: set[str] = set()
    for token in query_tokens:
        if token not in seen_query:
            seen_query.add(token)
            query_unique.append(token)

    text_unique: list[str] = []
    seen_text: set[str] = set()
    for token in text_tokens:
        if token not in seen_text:
            seen_text.add(token)
            text_unique.append(token)

    matched = 0
    for query_token in query_unique:
        if any(_tokens_match(query_token, text_token) for text_token in text_unique):
            matched += 1
    return matched / len(query_unique)


def parse_timestamp(value):
    """Parse an ISO string or numeric unix timestamp into float seconds."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        number = _safe_float(value, default=float("nan"))
        return number if math.isfinite(number) else None
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    normalized = text
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def is_expired(entry, now=None) -> bool:
    """Return True when the entry has an expiration timestamp in the past."""
    expires = parse_timestamp(_get(entry, "expires_at"))
    if expires is None:
        return False
    current = time.time() if now is None else _safe_float(now, default=time.time())
    return expires <= current


def recency_factor(timestamp, now=None, half_life_days: float = 30.0) -> float:
    """Exponential recency decay in [0, 1] with configurable half-life."""
    created = parse_timestamp(timestamp)
    if created is None or created <= 0:
        return 0.0
    current = time.time() if now is None else _safe_float(now, default=time.time())
    age = max(0.0, current - created)
    try:
        half_life_days = float(half_life_days)
    except (TypeError, ValueError):
        half_life_days = 30.0
    half_life_seconds = max(1.0, half_life_days * 86400.0)
    return 0.5 ** (age / half_life_seconds)


def importance_factor(entry) -> float:
    value = _safe_float(_get(entry, "importance", 1.0), default=1.0)
    return max(0.0, value)


def usage_bonus(entry, now=None) -> float:
    """Small bounded boost for frequently and recently used entries."""
    use_count_raw = _get(entry, "use_count", 0)
    try:
        use_count = max(0, int(use_count_raw or 0))
    except (TypeError, ValueError):
        use_count = 0
    count_bonus = min(use_count, 20) * 0.03
    last_used = parse_timestamp(_get(entry, "last_used_at"))
    recency_bonus = (
        0.15 * recency_factor(last_used, now, half_life_days=14.0)
        if last_used
        else 0.0
    )
    return count_bonus + recency_bonus


def score_entry(
    query,
    entry,
    now=None,
    *,
    half_life_days: float = 30.0,
    include_expired: bool = False,
) -> float:
    """Compute a deterministic hybrid relevance score for one entry."""
    current = time.time() if now is None else _safe_float(now, default=time.time())
    if not include_expired and is_expired(entry, current):
        return float("-inf")

    content = _get(entry, "content", "") or _get(entry, "text", "")
    overlap = lexical_overlap(query, content) if query else 0.0
    created = _get(entry, "created_at")
    if created in (None, 0, 0.0):
        created = _get(entry, "updated_at")
    recency = recency_factor(created, current, half_life_days)
    importance = importance_factor(entry)
    bonus = usage_bonus(entry, current)
    return (
        3.0 * overlap
        + 0.5 * recency
        + 0.3 * importance
        + bonus
    )


def score_entries(
    query,
    entries,
    now=None,
    *,
    half_life_days: float = 30.0,
    include_expired: bool = False,
) -> list[tuple[float, dict]]:
    """Return ``(score, entry)`` pairs sorted by relevance, deterministically."""
    current = time.time() if now is None else _safe_float(now, default=time.time())
    query_tokens = tokenize(query) if query else []
    scored: list[tuple[float, object, float, int, str]] = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            # Support dataclass-like entries as well as plain mappings.
            if not hasattr(entry, "content") and not hasattr(entry, "text"):
                continue
        if not include_expired and is_expired(entry, current):
            continue
        score = score_entry(
            query_tokens if query_tokens else "",
            entry,
            current,
            half_life_days=half_life_days,
            include_expired=include_expired,
        )
        created = parse_timestamp(_get(entry, "created_at")) or 0.0
        try:
            entry_id = int(_get(entry, "id", 0) or 0)
        except (TypeError, ValueError):
            entry_id = 0
        content = str(_get(entry, "content", "") or "")
        scored.append((score, entry, created, entry_id, content))
    scored.sort(key=lambda item: (-item[0], -item[2], -item[3], item[4]))
    return [(score, entry) for score, entry, _created, _id, _content in scored]


def select_relevant(
    query,
    entries,
    limit: int = 5,
    now=None,
    *,
    half_life_days: float = 30.0,
    include_expired: bool = False,
    require_query_match: bool = False,
) -> list[dict]:
    """Select up to ``limit`` entries ranked by hybrid relevance."""
    try:
        max_items = int(limit)
    except (TypeError, ValueError):
        max_items = 0
    if max_items <= 0:
        return []

    current = time.time() if now is None else _safe_float(now, default=time.time())
    scored = score_entries(
        query,
        entries,
        current,
        half_life_days=half_life_days,
        include_expired=include_expired,
    )
    query_tokens = tokenize(query) if query else []
    if require_query_match and query_tokens:
        matched = []
        for score, entry in scored:
            content = _get(entry, "content", "") or _get(entry, "text", "")
            if lexical_overlap(query_tokens, content) > 0.0:
                matched.append(entry)
        return matched[:max_items]
    return [entry for _score, entry in scored[:max_items]]


def dedupe_entries(entries, key: str = "content") -> list[dict]:
    """Keep the first occurrence of each normalized entry content."""
    seen: set[str] = set()
    unique: list[dict] = []
    for entry in entries or []:
        value = _get(entry, key, "")
        normalized = " ".join(str(value or "").lower().split())
        if not normalized:
            continue
        if normalized in seen:
            continue
        seen.add(normalized)
        unique.append(entry)
    return unique
