"""Best-effort host health collection and Russian summary formatting."""

from __future__ import annotations

import math
import os
import shutil
import socket
import ssl
import subprocess
import time


class SystemHealthCollector:
    """Collects disk, memory, load, uptime, systemd and TLS cert metrics.

    Every check is isolated: failures return ``None`` instead of raising, so
    a partially available host still produces a useful health snapshot.
    """

    def __init__(self, settings):
        self.settings = settings

    def collect(self) -> dict:
        return {
            "disk_percent": self._safe(self._disk),
            "mem_percent": self._safe(self._memory),
            "load_1m": self._safe(self._load),
            "uptime_sec": self._safe(self._uptime),
            "failed_units": self._safe(self._failed_units),
            "cert_days_left": self._safe(self._cert_days_left),
            "checked_at": time.time(),
        }

    @staticmethod
    def _safe(check):
        try:
            return check()
        except Exception:
            return None

    def _disk(self):
        try:
            usage = shutil.disk_usage("/")
            if not usage.total:
                return None
            return round(usage.used / usage.total * 100, 1)
        except Exception:
            return None

    def _memory(self):
        try:
            total = None
            available = None
            with open("/proc/meminfo", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        total = float(line.split()[1])
                    elif line.startswith("MemAvailable:"):
                        available = float(line.split()[1])
            if not total or available is None:
                return None
            return round((total - available) / total * 100, 1)
        except Exception:
            return None

    def _load(self):
        try:
            return float(os.getloadavg()[0])
        except Exception:
            return None

    def _uptime(self):
        try:
            with open("/proc/uptime", encoding="utf-8") as fh:
                first = fh.read().split()[0]
            return float(first)
        except Exception:
            return None

    def _failed_units(self):
        try:
            result = subprocess.run(
                ["systemctl", "--failed", "--no-legend", "--plain"],
                capture_output=True,
                text=True,
                timeout=2,
            )
            if getattr(result, "returncode", 0) != 0:
                return None
            output = result.stdout or ""
            return sum(1 for line in output.splitlines() if line.strip())
        except Exception:
            return None

    def _cert_days_left(self):
        try:
            domain = (
                getattr(self.settings, "watchdog_domain", "") or ""
            ).strip()
            if not domain:
                return None
            context = ssl.create_default_context()
            with socket.create_connection(
                (domain, 443), timeout=3
            ) as raw_sock:
                with context.wrap_socket(
                    raw_sock, server_hostname=domain
                ) as tls_sock:
                    cert = tls_sock.getpeercert()
            if not cert:
                return None
            not_after = cert.get("notAfter")
            if not not_after:
                return None
            expires = ssl.cert_time_to_seconds(not_after)
            return int(math.floor((expires - time.time()) / 86400))
        except Exception:
            return None


def _format_number(value) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number.is_integer():
        return str(int(number))
    return f"{number:.1f}".rstrip("0").rstrip(".")


def format_health_line(health: dict) -> str:
    """Format a compact Russian health line, omitting unavailable metrics."""
    health = health or {}
    parts: list[str] = []

    disk = health.get("disk_percent")
    if disk is not None:
        parts.append(f"диск занят на {_format_number(disk)}%")

    mem = health.get("mem_percent")
    if mem is not None:
        parts.append(f"память на {_format_number(mem)}%")

    failed = health.get("failed_units")
    if failed is not None:
        if failed:
            parts.append(f"сервисов с ошибками: {int(failed)}")
        else:
            parts.append("сервисов с ошибками нет")

    cert = health.get("cert_days_left")
    if cert is not None:
        parts.append(f"сертификат сайта истекает через {int(cert)} дн")

    if not parts:
        return "Данных о состоянии сервера нет."
    return "Основной сервер: " + ", ".join(parts) + "."
