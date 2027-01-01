"""Telegram alert delivery with deduplication, recovery, quiet hours and mute."""

from __future__ import annotations

import hashlib
import threading
import time

from ...core.telegram.callbacks import inline_keyboard
from ...observability import log

# Server parts in words a person understands.
_COMPONENT_DOWN = {
    "alice": (
        "Алиса отклоняет все запросы колонки: в .env на сервере нет "
        "WEBHOOK_SKILL_ID. Добавьте строку WEBHOOK_SKILL_ID=<ID навыка> и "
        "задеплойте заново."
    ),
    "opencode": "OpenCode на сервере не отвечает: задачи на сервере сейчас не пойдут.",
    "storage": "Не открывается база данных агента.",
    "telegram": "Есть перебои со связью с Telegram.",
}
_MEMORY_ALERTS: dict[str, dict] = {}
_MEMORY_LOCK = threading.Lock()
_MEMORY_MUTE = {"until": 0.0}


class TelegramAlertService:
    """Turns runtime issues into de-duplicated Telegram notifications."""

    def __init__(
        self,
        settings,
        store=None,
        send_fn=None,
        policy=None,
        action_service=None,
        now_fn=time.time,
        dedupe_seconds: float = 900.0,
    ):
        self.settings = settings
        self.store = store
        self.send_fn = send_fn
        self.policy = policy
        self.actions = action_service
        self._now = now_fn
        self.dedupe_seconds = float(dedupe_seconds)
        # (message, language) -> (extra text, buttons): the agent's own look at a
        # new problem. None when there is no agent.
        self.investigate = None
        self._active: dict[str, dict] = {}

    # -- state helpers ---------------------------------------------------

    @property
    def target_chat(self) -> str:
        raw = str(
            getattr(self.settings, "telegram_alert_chat_id", "")
            or getattr(self.settings, "telegram_chat_id", "")
            or ""
        ).strip()
        return raw

    def _get(self, key):
        if self.store is not None:
            try:
                return self.store.get_alert(key)
            except Exception:
                pass
        with _MEMORY_LOCK:
            item = _MEMORY_ALERTS.get(key)
            return dict(item) if item is not None else None

    def _set(self, key, **kwargs):
        if self.store is not None:
            try:
                self.store.set_alert(key, **kwargs)
                return
            except Exception:
                pass
        now = float(self._now())
        with _MEMORY_LOCK:
            existing = _MEMORY_ALERTS.get(key, {})
            existing = dict(existing)
            if "last_sent_at" not in kwargs or kwargs.get("last_sent_at") is None:
                kwargs.pop("last_sent_at", None)
                if existing:
                    kwargs["last_sent_at"] = existing.get("last_sent_at")
            if "muted_until" not in kwargs or kwargs.get("muted_until") is None:
                kwargs.pop("muted_until", None)
                if existing and key != "__mute__":
                    kwargs["muted_until"] = existing.get("muted_until")
            existing.update(kwargs)
            existing["updated_at"] = now
            if key != "__mute__":
                existing["active"] = bool(kwargs.get("active", existing.get("active", False)))
            _MEMORY_ALERTS[key] = existing

    def is_muted(self, now=None) -> bool:
        ts = float(self._now() if now is None else now)
        if self.store is not None:
            try:
                return float(self.store.get_alerts_muted_until() or 0.0) > ts
            except Exception:
                pass
        with _MEMORY_LOCK:
            return float(_MEMORY_MUTE.get("until") or 0.0) > ts

    def muted_until(self):
        if self.store is not None:
            try:
                value = float(self.store.get_alerts_muted_until() or 0.0)
                return value if value > float(self._now()) else 0.0
            except Exception:
                pass
        with _MEMORY_LOCK:
            value = float(_MEMORY_MUTE.get("until") or 0.0)
            return value if value > float(self._now()) else 0.0

    def mute(self, minutes) -> float:
        try:
            minutes = max(1, int(float(minutes)))
        except (TypeError, ValueError):
            minutes = int(getattr(self.settings, "telegram_alert_mute_minutes", 60))
        until = float(self._now()) + minutes * 60.0
        if self.store is not None:
            try:
                self.store.set_alerts_muted_until(until)
                return until
            except Exception:
                pass
        with _MEMORY_LOCK:
            _MEMORY_MUTE["until"] = until
        return until

    def unmute(self):
        if self.store is not None:
            try:
                self.store.set_alerts_muted_until(0.0)
            except Exception:
                pass
        with _MEMORY_LOCK:
            _MEMORY_MUTE["until"] = 0.0

    # -- delivery --------------------------------------------------------

    def allows(self, chat_id=None, *, critical=False) -> bool:
        """Whether a notification may go out now (mute, quiet hours)."""
        if critical:
            return True
        now = float(self._now())
        if self.is_muted(now=now):
            return False
        target = str(chat_id or self.target_chat or "")
        if self.policy is None or not target:
            return True
        chat_record = None
        if self.store is not None:
            try:
                chat_record = self.store.get_chat(target)
            except Exception:
                chat_record = None
        return bool(
            self.policy.notifications_allowed(
                target, critical=False, chat_record=chat_record, now=now
            )
        )

    def was_sent(self, key) -> bool:
        return self._get(str(key)) is not None

    def remember_sent(self, key, message="") -> None:
        self._set(
            str(key),
            severity="warn",
            active=False,
            message=str(message)[:500],
            last_sent_at=float(self._now()),
            muted_until=None,
        )

    def send_once(self, key, message, *, buttons=None, chat_id=None, critical=False) -> bool:
        """Deliver ``message`` unless one was already sent under ``key``."""
        if self.was_sent(key) or not self.allows(chat_id, critical=critical):
            return False
        sent = self._send(message, buttons=buttons, chat_id=chat_id)
        if sent:
            self.remember_sent(key, message)
        return sent

    def _default_buttons(self, key="") -> dict:
        rows = [
            [
                ("Статус", "status:refresh"),
                ("Логи", "logs:main"),
            ],
            [
                (
                    "Mute 1 ч",
                    "alerts:mute:60",
                ),
                ("Проверить", "alerts:refresh"),
            ],
        ]
        return inline_keyboard(rows)

    def _send(self, text, *, buttons=None, disable_notification=False, chat_id=None):
        send = self.send_fn
        if not callable(send):
            log("alert send unavailable", text[:120])
            return False
        target = str(chat_id or self.target_chat or "")
        try:
            try:
                return bool(
                    send(
                        target,
                        text,
                        buttons=buttons,
                        disable_notification=disable_notification,
                    )
                )
            except TypeError:
                return bool(send(target, text))
        except Exception as exc:
            log("alert send failed", repr(exc))
            return False

    def raise_alert(
        self,
        key,
        message,
        *,
        severity="warn",
        critical=False,
        buttons=None,
        dedupe_window=None,
        chat_id=None,
        force=False,
    ) -> bool:
        key = str(key or "").strip()
        message = str(message or "").strip()
        if not key or not message:
            return False
        now = float(self._now())
        if self.is_muted(now=now) and not critical:
            return False
        if self.policy is not None:
            target = str(chat_id or self.target_chat or "")
            chat_record = None
            if self.store is not None and target:
                try:
                    chat_record = self.store.get_chat(target)
                except Exception:
                    chat_record = None
            if target and not self.policy.notifications_allowed(
                target, critical=bool(critical), chat_record=chat_record, now=now
            ):
                return False
        existing = self._get(key) or {}
        if not force and existing.get("active"):
            same = (
                str(existing.get("message") or "") == message
                and str(existing.get("severity") or "") == str(severity or "")
            )
            last_sent = float(existing.get("last_sent_at") or 0.0)
            window = (
                self.dedupe_seconds
                if dedupe_window is None
                else float(dedupe_window)
            )
            if same and (now - last_sent) < window:
                return False
        markup = buttons if buttons is not None else self._default_buttons(key)
        sent = self._send(
            message,
            buttons=markup,
            disable_notification=not bool(critical),
            chat_id=chat_id,
        )
        if sent:
            self._set(
                key,
                severity=str(severity or ""),
                active=True,
                message=message,
                last_sent_at=now,
                muted_until=existing.get("muted_until"),
            )
        return sent

    def resolve(self, key, message="", *, chat_id=None) -> bool:
        key = str(key or "").strip()
        existing = self._get(key)
        if not existing or not existing.get("active"):
            return False
        text = str(message or "").strip() or (
            "Проблема устранена: " + str(existing.get("message") or key)[:300]
        )
        now = float(self._now())
        sent = False
        if not self.is_muted(now=now):
            sent = self._send(text, buttons=None, chat_id=chat_id)
        else:
            sent = True
        self._set(
            key,
            severity=str(existing.get("severity") or ""),
            active=False,
            message=text,
            last_sent_at=now if sent else existing.get("last_sent_at"),
            muted_until=existing.get("muted_until"),
        )
        return sent

    def notify_watchdog_text(self, text, *, critical=False) -> bool:
        """Adapter for HealthWatchdog one-argument notify callbacks."""
        raw = " ".join(str(text or "").split())
        if not raw:
            return False
        digest = hashlib.sha1(raw.casefold().encode("utf-8")).hexdigest()[:12]
        if raw.casefold().startswith(("проблема устранена", "восстановлено")):
            return self.resolve(f"watchdog:{digest}", raw)
        return self.raise_alert(
            f"watchdog:{digest}",
            raw,
            severity="warn",
            critical=critical,
            dedupe_window=300.0,
        )

    def handle_issues(self, issues, *, source="health") -> list[str]:
        """Process (key, message) issue pairs, resolving disappeared alerts."""
        sent = []
        active_keys = set()
        for item in issues or ():
            try:
                key, message = item
            except (TypeError, ValueError):
                key = str(item)
                message = str(item)
            full_key = f"{source}:{key}"
            active_keys.add(full_key)
            if (self._get(full_key) or {}).get("active"):
                continue  # already told; the next word is that it is fixed
            text, buttons = self._investigated(str(message))
            if self.raise_alert(full_key, text, severity="warn", buttons=buttons):
                sent.append(full_key)
        if self.store is not None:
            try:
                states = self.store.list_alert_states()
            except Exception:
                states = []
            for state in states:
                key = str(state.get("key") or "")
                if (
                    key.startswith(f"{source}:")
                    and state.get("active")
                    and key not in active_keys
                ):
                    # Say which one: the first paragraph is the problem itself.
                    told = str(state.get("message") or "").split("\n\n")[0]
                    self.resolve(
                        key,
                        f"Проблема устранена: {told}" if told else "Проблема устранена.",
                    )
        return sent

    def _investigated(self, message):
        """``message`` with the agent's findings, and buttons to act on them."""
        if self.investigate is None or not self.allows():
            return message, None
        try:
            extra, rows = self.investigate(message)
        except Exception as exc:
            log("alert investigation failed", repr(exc)[:200])
            return message, None
        if not extra:
            return message, None
        buttons = self._default_buttons()
        if rows:
            buttons = {"inline_keyboard": inline_keyboard(rows)["inline_keyboard"]
                       + buttons["inline_keyboard"]}
        return f"{message}\n\n{extra}", buttons

    def evaluate_runtime(
        self,
        *,
        components=None,
        outbox_stats=None,
        session_stats=None,
        now=None,
    ) -> list[str]:
        """Evaluate service/backlog/job/compaction conditions into alerts."""
        issues: list[tuple[str, str]] = []
        if isinstance(components, dict):
            for name, info in components.items():
                if not isinstance(info, dict):
                    continue
                status = str(info.get("status") or "").lower()
                state = str(info.get("state") or "").lower()
                if status in ("degraded", "error", "open") or state in (
                    "open",
                    "half-open",
                    "half_open",
                ):
                    issues.append(
                        (
                            f"component:{name}",
                            _COMPONENT_DOWN.get(
                                name, f"Компонент {name}: {status or state}."
                            ),
                        )
                    )
        if isinstance(outbox_stats, dict):
            pending = int(
                outbox_stats.get("pending")
                or outbox_stats.get("queued")
                or outbox_stats.get("due")
                or 0
            )
            failed = int(outbox_stats.get("failed") or 0)
            if pending >= 50:
                issues.append(
                    ("outbox:backlog", f"Очередь доставки выросла: {pending} сообщений.")
                )
            if failed > 0:
                issues.append(
                    ("outbox:failed", f"В очереди доставки есть ошибки: {failed}.")
                )
        if isinstance(session_stats, dict):
            consecutive = int(session_stats.get("consecutive_failures") or 0)
            if consecutive >= 2:
                issues.append(
                    (
                        "context:compaction",
                        f"Сжатие контекста падает подряд: {consecutive} раз.",
                    )
                )
        # Earlier versions kept one counter alert for failed jobs. Failures are
        # now reported one by one (failures.py), so drop it without a word.
        if (self._get("runtime:jobs:failed") or {}).get("active"):
            self.remember_sent("runtime:jobs:failed")
        return self.handle_issues(issues, source="runtime")

    def send_test(self, user_id="", chat_id=""):
        return self.raise_alert(
            f"test:{int(self._now())}",
            "Тестовое уведомление Matrix Alice: алерты работают.",
            severity="info",
            critical=True,
            chat_id=chat_id or user_id or None,
            force=True,
        )

    def status(self) -> dict:
        active = []
        if self.store is not None:
            try:
                active = [
                    item
                    for item in self.store.list_alert_states()
                    if item.get("key") != "__mute__" and item.get("active")
                ]
            except Exception:
                active = []
        else:
            with _MEMORY_LOCK:
                active = [
                    dict(item, key=key)
                    for key, item in _MEMORY_ALERTS.items()
                    if key != "__mute__" and item.get("active")
                ]
        return {
            "target_chat": self.target_chat,
            "muted_until": self.muted_until(),
            "muted": self.is_muted(),
            "active": active,
            "active_count": len(active),
        }


__all__ = ["TelegramAlertService"]
