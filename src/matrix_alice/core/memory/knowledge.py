"""Kinds of knowledge, how far each can be trusted, and what may replace what."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

# What a memory is about.
KINDS = (
    "fact",  # something true about the user (semantic)
    "profile",  # the same, noticed in passing
    "episode",  # something that happened
    "procedure",  # how the user likes work done
    "project",  # state and decisions of a project
    "observation",  # the agent's own noticing or guess
    "note",  # the agent's working notes (Matrix Notes)
)
CONFIRMED = "confirmed"  # the user said to keep it
OBSERVED = "observed"  # the user said it in passing
INFERRED = "inferred"  # the agent concluded it
EXTERNAL = "external"  # somebody else wrote it
TRUST_LEVELS = (CONFIRMED, OBSERVED, INFERRED, EXTERNAL)
_RANK = {EXTERNAL: 0, INFERRED: 1, OBSERVED: 2, CONFIRMED: 3}

ACTIVE = "active"
SUPERSEDED = "superseded"
DISPUTED = "disputed"  # contradicts something better known; the user decides

LABELS = {
    CONFIRMED: "",
    OBSERVED: "замечено",
    INFERRED: "предположение",
    EXTERNAL: "из внешнего источника",
}
_QUOTED_RE = re.compile(r"<<<.*?(?:>>>|$)", re.S)
MAX_CONTENT = 500


def can_replace(new_trust: str, old_trust: str) -> bool:
    """Weaker knowledge never overwrites stronger, and foreign text nothing."""
    if new_trust == EXTERNAL:
        return False
    return _RANK.get(new_trust, 0) >= _RANK.get(old_trust, CONFIRMED)


def labelled(entry: dict) -> str:
    content = str(entry.get("content") or "")
    marks = [LABELS.get(str(entry.get("trust") or CONFIRMED), "")]
    if entry.get("status") == DISPUTED:
        marks.append("противоречит другому")
    mark = ", ".join(m for m in marks if m)
    return f"{content} ({mark})" if mark else content


def own_words(text: str) -> str:
    """What the user typed, without the quoted text of files and letters."""
    return _QUOTED_RE.sub(" ", str(text or "")).strip()


@dataclass
class Proposed:
    content: str
    kind: str = "observation"
    trust: str = INFERRED
    subject: str = ""
    importance: float = 1.0
    replaces: int = 0


def parse_extraction(answer: str) -> list[Proposed]:
    """What the model proposes to remember; it can never mark it confirmed."""
    text = str(answer or "")
    try:
        data = json.loads(text[text.index("{") : text.rindex("}") + 1])
        items = data.get("items") or []
    except (ValueError, AttributeError):
        return []
    found = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        content = " ".join(str(item.get("content") or "").split())[:MAX_CONTENT]
        if not content:
            continue
        kind = str(item.get("kind") or "observation")
        try:
            importance = min(2.0, max(0.1, float(item.get("importance") or 1.0)))
        except (TypeError, ValueError):
            importance = 1.0
        try:
            replaces = int(item.get("replaces") or 0)
        except (TypeError, ValueError):
            replaces = 0
        trust = OBSERVED if item.get("trust") == OBSERVED else INFERRED
        # A way of working is taken only from what the user said.
        if kind == "procedure" and trust != OBSERVED:
            continue
        found.append(
            Proposed(
                content=content,
                kind=kind if kind in KINDS else "observation",
                trust=trust,
                subject=" ".join(str(item.get("subject") or "").split())[:60],
                importance=importance,
                replaces=replaces,
            )
        )
    return found[:12]


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]{2,}", text.lower()))


def near_duplicates(entries: list, threshold: float = 0.85) -> list[tuple[dict, dict]]:
    """``(keep, drop)`` pairs of entries that say almost the same."""
    ordered = sorted(
        entries,
        key=lambda e: (_RANK.get(e.get("trust") or CONFIRMED, 3), float(e.get("updated_at") or 0)),
        reverse=True,
    )
    kept: list[tuple[dict, set]] = []
    pairs = []
    for entry in ordered:
        words = _words(str(entry.get("content") or ""))
        for other, other_words in kept:
            union = words | other_words
            if union and len(words & other_words) / len(union) >= threshold:
                pairs.append((other, entry))
                break
        else:
            kept.append((entry, words))
    return pairs
