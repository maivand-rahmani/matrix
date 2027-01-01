"""Periodic host health watchdog with alert de-duplication and recovery."""

from __future__ import annotations

import threading
import time

from ...integrations.system import format_health_line
from ...observability import log


class HealthWatchdog:
    """Evaluates health snapshots and notifies only about new/resolved issues."""

    def __init__(
        self,
        settings,
        collector,
        notify=None,
        now_fn=time.time,
        issue_callback=None,
    ):
        self.settings = settings
        self.collector = collector
        self.notify = notify
        self.issue_callback = issue_callback
        self._now_fn = now_fn
        self._lock = threading.Lock()
        self._active: dict[str, str] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_check: float | None = None

    def evaluate(self, health: dict) -> list[tuple[str, str]]:
        issues: list[tuple[str, str]] = []

        disk = health.get("disk_percent")
        if disk is not None and disk > self.settings.disk_warn_percent:
            issues.append(
                ("disk", f"На основном сервере диск занят на {disk}%.")
            )

        mem = health.get("mem_percent")
        if mem is not None and mem > self.settings.mem_warn_percent:
            issues.append(
                ("mem", f"На основном сервере занято {mem}% памяти.")
            )

        cert = health.get("cert_days_left")
        if cert is not None and cert <= self.settings.cert_warn_days:
            issues.append(
                ("cert", f"Сертификат сайта истекает через {cert} дн.")
            )

        failed = health.get("failed_units")
        if failed is not None and failed > 0:
            issues.append(
                (
                    "failed_units",
                    f"На основном сервере есть службы с ошибками: {failed}.",
                )
            )

        return issues

    def check_once(self) -> list[str]:
        with self._lock:
            try:
                health = self.collector.collect()
            except Exception as exc:
                log("watchdog collect failed", repr(exc))
                return []
            self.last_check = self._now_fn()
            issues = self.evaluate(health)
            active_now = {key: message for key, message in issues}

            new_messages: list[str] = []
            if callable(self.issue_callback):
                for key, message in active_now.items():
                    if key not in self._active:
                        new_messages.append(message)
                try:
                    self.issue_callback(issues)
                except Exception as exc:
                    log("watchdog issue callback failed", repr(exc))
                self._active = active_now
                return new_messages

            for key, message in active_now.items():
                if key not in self._active:
                    new_messages.append(message)
                    self._notify(message)

            for key, old_message in list(self._active.items()):
                if key not in active_now:
                    self._notify(f"Проблема устранена: {old_message}")

            self._active = active_now
            return new_messages

    def _notify(self, text: str) -> None:
        if self.notify is None:
            return
        try:
            self.notify(text)
        except Exception as exc:
            log("watchdog notify failed", repr(exc))

    def snapshot(self) -> str:
        try:
            health = self.collector.collect()
            return format_health_line(health)
        except Exception:
            return "Состояние сервера сейчас недоступно."

    def run_loop(self) -> None:
        try:
            interval = float(self.settings.watchdog_interval)
        except (TypeError, ValueError):
            interval = 300.0
        if interval <= 0:
            interval = 0.1
        while not self._stop.is_set():
            try:
                self.check_once()
            except Exception as exc:
                log("watchdog check failed", repr(exc))
            if self._stop.wait(interval):
                break

    def start(self):
        if not self.settings.watchdog_enabled:
            return None
        if self._thread is not None and self._thread.is_alive():
            return self._thread
        self._stop.clear()
        thread = threading.Thread(
            target=self.run_loop, name="health-watchdog", daemon=True
        )
        self._thread = thread
        thread.start()
        return thread

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        thread = self._thread
        if (
            thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(timeout=timeout)
        self._thread = None
