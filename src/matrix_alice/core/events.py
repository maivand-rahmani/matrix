"""Something that happened, whoever noticed it."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Event:
    type: str  # dotted, such as "task.finished" or "github.release"
    subject: str = ""  # one line a person can read
    payload: dict = field(default_factory=dict)
    source: str = ""
    user_id: str = ""  # "" means the owner
    key: str = ""  # the same key is the same event and is kept once
    untrusted: bool = False  # the text was written by somebody else
    id: int = 0
    created_at: float = 0.0
    attempts: int = 0


def matches(event: Event, pattern: str) -> bool:
    """``"github"``, ``"github.release"`` or ``"mail.new:invoice"``.

    The part before the colon names a type or a family of types; the part
    after it must appear in the subject.
    """
    kind, _, needle = str(pattern or "").partition(":")
    kind = kind.strip().rstrip(".*")
    if not kind:
        return False
    if event.type != kind and not event.type.startswith(kind + "."):
        return False
    return not needle.strip() or needle.strip().lower() in event.subject.lower()
