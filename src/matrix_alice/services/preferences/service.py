"""User preference service: voice commands, storage and prompt instructions."""

from __future__ import annotations

from datetime import datetime, timezone

from ...core.dialogue.models import SpokenReply
from ...core.preferences import (
    UserPreferences,
    canonical_timezone_name,
    describe as describe_preferences,
    is_quiet_now,
    is_timezone_show_command,
    parse_preference_command,
    style_instruction as build_style_instruction,
    timezone_from_name,
)


class PreferenceService:
    """Handles preference commands and exposes per-user settings."""

    def __init__(self, settings, store, identity=None):
        self.settings = settings
        self.store = store
        self.identity = identity

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.settings, "preferences_enabled", False))

    def _uid(self, user_id):
        if not user_id:
            return ""
        identity = self.identity
        if identity is None:
            return user_id
        for name in ("resolve", "resolve_canonical_id", "canonical_user_id"):
            resolver = getattr(identity, name, None)
            if callable(resolver):
                try:
                    resolved = resolver(user_id)
                except Exception:
                    return user_id
                return str(resolved or user_id)
        return user_id

    def _default_timezone_name(self) -> str:
        raw = getattr(self.settings, "user_timezone", "") or ""
        canonical = canonical_timezone_name(raw) if raw else None
        return canonical or "UTC"

    def _timezone(self):
        """Timezone from settings (kept for backward compatibility)."""
        return timezone_from_name(self._default_timezone_name()) or timezone.utc

    def get(self, user_id) -> UserPreferences:
        if not self.enabled or not user_id:
            return UserPreferences()
        uid = self._uid(user_id)
        try:
            return self.store.get(uid)
        except Exception:
            return UserPreferences()

    def update(self, user_id, **changes) -> UserPreferences:
        if not self.enabled or not user_id:
            return UserPreferences()
        uid = self._uid(user_id)
        if "timezone" in changes:
            raw = changes.get("timezone")
            if raw is None or not str(raw).strip():
                changes["timezone"] = ""
            else:
                canonical = canonical_timezone_name(str(raw))
                if canonical is None:
                    # Invalid timezone names are ignored like invalid styles.
                    changes.pop("timezone", None)
                else:
                    changes["timezone"] = canonical
        return self.store.update(uid, **changes)

    # -- timezone resolution ---------------------------------------------

    def resolve_timezone_name(self, user_id, fallback=None) -> str:
        """Resolve the effective timezone name for a user."""
        prefs = self.get(user_id)
        if prefs.timezone:
            canonical = canonical_timezone_name(prefs.timezone)
            if canonical:
                return canonical
        if fallback is not None:
            if isinstance(fallback, str):
                canonical = canonical_timezone_name(fallback)
            else:
                key = getattr(fallback, "key", None)
                canonical = canonical_timezone_name(key) if key else None
                if canonical is None:
                    try:
                        tz_name = fallback.tzname(None)
                    except Exception:
                        tz_name = None
                    canonical = (
                        canonical_timezone_name(tz_name) if tz_name else None
                    )
            if canonical:
                return canonical
        return self._default_timezone_name()

    # Friendly alias for per-user timezone name lookup.
    def timezone_name(self, user_id, fallback=None) -> str:
        return self.resolve_timezone_name(user_id, fallback=fallback)

    def resolve_timezone(self, user_id, fallback=None):
        """Resolve the effective ``tzinfo`` for a user with safe fallback."""
        uid = self._uid(user_id)
        prefs = self.get(uid)
        if prefs.timezone:
            tz = timezone_from_name(prefs.timezone)
            if tz is not None:
                return tz
        if fallback is not None:
            if isinstance(fallback, str):
                tz = timezone_from_name(fallback)
                if tz is not None:
                    return tz
            elif hasattr(fallback, "utcoffset"):
                return fallback
        tz = timezone_from_name(self._default_timezone_name())
        return tz or timezone.utc

    # -- commands --------------------------------------------------------

    def handle(
        self, raw_command: str, normalized: str, user_id: str
    ) -> SpokenReply | None:
        if not self.enabled:
            return None
        uid = self._uid(user_id)
        if is_timezone_show_command(raw_command, normalized):
            name = self.resolve_timezone_name(uid)
            return SpokenReply(
                text=f"Твой часовой пояс: {name}.", end_session=False
            )
        updates = parse_preference_command(raw_command, normalized)
        if not updates:
            return None
        if uid:
            self.update(uid, **updates)
        return SpokenReply(text=_confirmation(updates), end_session=False)

    def is_quiet(self, user_id, now=None) -> bool:
        prefs = self.get(user_id)
        tz = self.resolve_timezone(user_id)
        if now is None:
            local_now = datetime.now(tz)
        elif now.tzinfo is not None:
            local_now = now.astimezone(tz)
        else:
            local_now = now
        return is_quiet_now(prefs, local_now)

    def style_instruction(self, user_id) -> str:
        return build_style_instruction(self.get(user_id))

    def prefer_telegram(self, user_id) -> bool:
        return bool(self.get(user_id).prefer_telegram)

    def describe(self, user_id) -> str:
        return describe_preferences(self.get(user_id))

    def format_preferences(self, user_id) -> str:
        return self.describe(user_id)


def _spoken_hhmm(value: str) -> str:
    """Render ``08:00`` as ``8:00`` for a natural spoken confirmation."""
    try:
        hour, minute = value.split(":", 1)
        return f"{int(hour)}:{minute}"
    except (AttributeError, ValueError):
        return str(value)


def _confirmation(updates: dict) -> str:
    parts: list[str] = []
    if "quiet_start" in updates or "quiet_end" in updates:
        start = updates.get("quiet_start", "")
        end = updates.get("quiet_end", "")
        if start and end:
            parts.append(
                f"Тихие часы: с {_spoken_hhmm(start)} "
                f"до {_spoken_hhmm(end)}."
            )
        else:
            parts.append("Выключил тихие часы.")
    style = updates.get("response_style")
    if style == "short":
        parts.append("Хорошо, буду отвечать коротко.")
    elif style == "detailed":
        parts.append("Хорошо, буду отвечать подробно.")
    elif style == "normal":
        parts.append("Хорошо, буду отвечать обычно.")
    if updates.get("avoid_tech") is True:
        parts.append("Хорошо, буду говорить простыми словами.")
    elif updates.get("avoid_tech") is False:
        parts.append("Хорошо, буду использовать технические детали.")
    if updates.get("prefer_telegram") is True:
        parts.append("Понял, буду писать в Telegram.")
    elif updates.get("prefer_telegram") is False:
        parts.append("Хорошо, отвечаю голосом.")
    if updates.get("quiet") is True:
        parts.append("Включил тихий режим.")
    elif updates.get("quiet") is False:
        parts.append("Включил звук.")
    if "timezone" in updates:
        tz = updates.get("timezone") or ""
        if tz:
            parts.append(f"Хорошо, часовой пояс: {tz}.")
        else:
            parts.append("Сбросил часовой пояс на стандартный.")
    if not parts:
        return "Хорошо, запомнил."
    return " ".join(parts)
