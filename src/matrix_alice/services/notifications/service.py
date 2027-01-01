"""Unified notification delivery: Telegram first, voice fallback."""

from __future__ import annotations

from ...observability import log


class NotificationService:
    """Sends text notifications via Telegram, falling back to a voice callable."""

    def __init__(self, telegram=None, voice=None):
        self.telegram = telegram
        self.voice = voice

    @property
    def _telegram_available(self) -> bool:
        telegram = self.telegram
        if telegram is None:
            return False
        try:
            return bool(getattr(telegram, "available", True))
        except Exception:
            return False

    @property
    def available(self) -> bool:
        return self._telegram_available or self.voice is not None

    def send(
        self,
        user_id,
        text,
        *,
        buttons=None,
        disable_notification: bool = False,
    ) -> bool:
        clean = str(text or "").strip()
        if not clean:
            return False

        if self._telegram_available:
            try:
                kwargs = {}
                if buttons is not None:
                    kwargs["buttons"] = buttons
                if disable_notification:
                    kwargs["disable_notification"] = True
                if self.telegram.send(user_id, clean, **kwargs):
                    return True
            except Exception as exc:
                log(
                    "notification telegram failed",
                    type(exc).__name__,
                    str(exc)[:200],
                )

        if str(user_id or "").startswith("tg:"):
            return False

        if self.voice is not None:
            try:
                return bool(self.voice(clean))
            except Exception as exc:
                log(
                    "notification voice failed",
                    type(exc).__name__,
                    str(exc)[:200],
                )
                return False
        return False
