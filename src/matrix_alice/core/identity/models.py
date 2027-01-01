"""Pure identity structures and helpers for cross-channel profiles.

Nothing here performs I/O or touches storage: it only normalizes channel
identities, validates one-time link codes and carries immutable value objects.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field

CHANNEL_YANDEX = "yandex"
CHANNEL_TELEGRAM = "telegram"
CHANNELS = (CHANNEL_YANDEX, CHANNEL_TELEGRAM)

LINK_CODE_LENGTH = 6
LINK_CODE_TTL_SECONDS = 600

STATUS_LINKED = "linked"
STATUS_EXPIRED = "expired"
STATUS_USED = "used"
STATUS_INVALID = "invalid"
STATUS_CONFLICT = "conflict"
STATUS_SAME_IDENTITY = "same_identity"

_CHANNEL_ALIASES = {
    "yandex": CHANNEL_YANDEX,
    "ya": CHANNEL_YANDEX,
    "яндекс": CHANNEL_YANDEX,
    "алиса": CHANNEL_YANDEX,
    "alice": CHANNEL_YANDEX,
    "telegram": CHANNEL_TELEGRAM,
    "tg": CHANNEL_TELEGRAM,
    "телеграм": CHANNEL_TELEGRAM,
    "телеграмм": CHANNEL_TELEGRAM,
}

_DIGITS_RE = re.compile(r"\D+")


def normalize_channel(channel) -> str:
    """Return a canonical channel name ("yandex" / "telegram")."""
    text = str(channel or "").strip().lower()
    if not text:
        return CHANNEL_YANDEX
    return _CHANNEL_ALIASES.get(text, text)


def infer_channel(user_id) -> str:
    """Infer the channel from the raw user-id format used by the app."""
    text = str(user_id or "").strip().lower()
    if text.startswith("tg:") or text.startswith("telegram:"):
        return CHANNEL_TELEGRAM
    return CHANNEL_YANDEX


def normalize_identity(user_id, channel=None) -> tuple[str, str]:
    """Normalize ``(channel, user_id)`` into a stable storage key.

    Telegram ids are stored with the ``tg:`` prefix already used by the
    Telegram bridge, so both ``("telegram", "123")`` and ``"tg:123"`` map to
    the same identity.
    """
    raw = str(user_id or "").strip()
    normalized_channel = (
        normalize_channel(channel) if channel else infer_channel(raw)
    )
    if normalized_channel == CHANNEL_TELEGRAM:
        if raw and not raw.lower().startswith("tg:"):
            raw = f"tg:{raw}"
    return normalized_channel, raw


def channel_label(channel) -> str:
    normalized = normalize_channel(channel)
    if normalized == CHANNEL_TELEGRAM:
        return "Telegram"
    if normalized == CHANNEL_YANDEX:
        return "Яндекс"
    return normalized or "канал"


def normalize_link_code(raw) -> str | None:
    """Extract a numeric one-time code (exactly six digits) or ``None``."""
    if raw is None:
        return None
    text = str(raw).strip().replace("-", "").replace(" ", "")
    if not text or not text.isdigit():
        return None
    digits = _DIGITS_RE.sub("", text)
    if len(digits) != LINK_CODE_LENGTH:
        return None
    return digits


def generate_link_code(length: int = LINK_CODE_LENGTH, rng=None) -> str:
    """Generate a numeric one-time code.

    ``rng`` is an injectable deterministic source exposing ``randrange(n)``
    (for example ``random.Random(1)``).  Without it ``secrets`` is used so
    codes are not guessable in production.
    """
    length = max(1, int(length))
    if rng is not None:
        return "".join(str(int(rng.randrange(10)) % 10) for _ in range(length))
    alphabet = "0123456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


@dataclass(frozen=True)
class IdentityRecord:
    """One channel identity mapped to a canonical profile id."""

    user_id: str
    channel: str
    canonical_user_id: str
    linked_at: float = 0.0


@dataclass(frozen=True)
class IdentityProfile:
    """Resolved canonical profile with all known channel identities."""

    canonical_id: str
    user_id: str = ""
    channel: str = ""
    identities: tuple[IdentityRecord, ...] = field(default_factory=tuple)

    @property
    def linked_channels(self) -> tuple[str, ...]:
        channels = {record.channel for record in self.identities}
        if self.channel:
            channels.add(self.channel)
        return tuple(sorted(channels))

    @property
    def linked(self) -> bool:
        """Whether more than one channel identity belongs to the profile."""
        channels = self.linked_channels
        if len(channels) > 1:
            return True
        return any(
            record.canonical_user_id
            and record.user_id
            and record.canonical_user_id != record.user_id
            for record in self.identities
        )


@dataclass(frozen=True)
class LinkCode:
    """A one-time link code stored for a user identity."""

    code: str
    user_id: str
    channel: str
    canonical_user_id: str
    created_at: float = 0.0
    expires_at: float = 0.0
    used_at: float | None = None

    @property
    def used(self) -> bool:
        return self.used_at is not None

    def is_expired(self, now: float) -> bool:
        return float(self.expires_at) <= float(now)


@dataclass(frozen=True)
class LinkResult:
    """Outcome of redeeming a one-time link code."""

    ok: bool
    status: str
    canonical_id: str = ""
    message: str = ""


__all__ = [
    "CHANNELS",
    "CHANNEL_TELEGRAM",
    "CHANNEL_YANDEX",
    "LINK_CODE_LENGTH",
    "LINK_CODE_TTL_SECONDS",
    "STATUS_CONFLICT",
    "STATUS_EXPIRED",
    "STATUS_INVALID",
    "STATUS_LINKED",
    "STATUS_SAME_IDENTITY",
    "STATUS_USED",
    "IdentityProfile",
    "IdentityRecord",
    "LinkCode",
    "LinkResult",
    "channel_label",
    "generate_link_code",
    "infer_channel",
    "normalize_channel",
    "normalize_identity",
    "normalize_link_code",
]
