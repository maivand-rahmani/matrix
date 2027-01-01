import math
import ssl
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import ANY, mock_open, patch

from matrix_alice.config import Settings
from matrix_alice.integrations.system import (
    SystemHealthCollector,
    format_health_line,
)
from matrix_alice.services.watchdog.service import HealthWatchdog


class FakeCollector:
    def __init__(self, health=None, error=None):
        self.health = dict(health) if health is not None else {}
        self.error = error
        self.calls = 0

    def collect(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return dict(self.health)


class WatchdogEvaluateTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings()
        self.watchdog = HealthWatchdog(self.settings, FakeCollector({}))

    def test_healthy_and_missing_values(self):
        self.assertEqual(
            self.watchdog.evaluate(
                {
                    "disk_percent": 50.0,
                    "mem_percent": 40.0,
                    "cert_days_left": 30,
                    "failed_units": 0,
                }
            ),
            [],
        )
        self.assertEqual(
            self.watchdog.evaluate(
                {
                    "disk_percent": None,
                    "mem_percent": None,
                    "cert_days_left": None,
                    "failed_units": None,
                }
            ),
            [],
        )

    def test_disk_threshold(self):
        self.assertEqual(
            self.watchdog.evaluate({"disk_percent": 85}), []
        )
        self.assertEqual(
            self.watchdog.evaluate({"disk_percent": 86}),
            [("disk", "На основном сервере диск занят на 86%.")],
        )

    def test_memory_threshold(self):
        self.assertEqual(self.watchdog.evaluate({"mem_percent": 90}), [])
        self.assertEqual(
            self.watchdog.evaluate({"mem_percent": 91}),
            [("mem", "На основном сервере занято 91% памяти.")],
        )

    def test_cert_threshold(self):
        self.assertEqual(
            self.watchdog.evaluate({"cert_days_left": 15}), []
        )
        self.assertEqual(
            self.watchdog.evaluate({"cert_days_left": 14}),
            [("cert", "Сертификат сайта истекает через 14 дн.")],
        )

    def test_failed_units_threshold(self):
        self.assertEqual(self.watchdog.evaluate({"failed_units": 0}), [])
        self.assertEqual(
            self.watchdog.evaluate({"failed_units": 2}),
            [
                (
                    "failed_units",
                    "На основном сервере есть службы с ошибками: 2.",
                )
            ],
        )

    def test_multiple_issues_order(self):
        issues = self.watchdog.evaluate(
            {
                "disk_percent": 95,
                "mem_percent": 95,
                "cert_days_left": 3,
                "failed_units": 1,
            }
        )
        self.assertEqual(
            [key for key, _ in issues],
            ["disk", "mem", "cert", "failed_units"],
        )

    def test_custom_thresholds(self):
        settings = Settings(
            disk_warn_percent=70, mem_warn_percent=75, cert_warn_days=5
        )
        watchdog = HealthWatchdog(settings, FakeCollector({}))
        self.assertEqual(
            watchdog.evaluate(
                {
                    "disk_percent": 71,
                    "mem_percent": 76,
                    "cert_days_left": 6,
                }
            ),
            [
                ("disk", "На основном сервере диск занят на 71%."),
                ("mem", "На основном сервере занято 76% памяти."),
            ],
        )


class HealthWatchdogCheckTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings()
        self.notifications = []

    def make(self, health=None, error=None, notify="append"):
        collector = FakeCollector(health, error)
        notify_fn = (
            self.notifications.append if notify == "append" else notify
        )
        watchdog = HealthWatchdog(
            self.settings,
            collector,
            notify=notify_fn,
            now_fn=lambda: 1234.5,
        )
        return watchdog, collector

    def test_new_alert_notifies_once(self):
        watchdog, collector = self.make({"disk_percent": 95})
        disk_msg = "На основном сервере диск занят на 95%."

        self.assertEqual(watchdog.check_once(), [disk_msg])
        self.assertEqual(self.notifications, [disk_msg])
        self.assertEqual(watchdog.last_check, 1234.5)
        self.assertEqual(watchdog._active.keys(), {"disk"})

        self.notifications.clear()
        self.assertEqual(watchdog.check_once(), [])
        self.assertEqual(self.notifications, [])

    def test_only_new_issue_is_reported_and_recovery_notified(self):
        watchdog, collector = self.make(
            {
                "disk_percent": 95,
                "mem_percent": 10,
                "cert_days_left": 100,
                "failed_units": 0,
            }
        )
        disk_msg = "На основном сервере диск занят на 95%."
        mem_msg = "На основном сервере занято 95% памяти."
        watchdog.check_once()

        collector.health = {
            "disk_percent": 95,
            "mem_percent": 95,
            "cert_days_left": 100,
            "failed_units": 0,
        }
        self.notifications.clear()
        self.assertEqual(watchdog.check_once(), [mem_msg])
        self.assertEqual(self.notifications, [mem_msg])

        collector.health = {
            "disk_percent": 50,
            "mem_percent": 95,
            "cert_days_left": 100,
            "failed_units": 0,
        }
        self.notifications.clear()
        self.assertEqual(watchdog.check_once(), [])
        self.assertEqual(
            self.notifications, [f"Проблема устранена: {disk_msg}"]
        )

        collector.health = {
            "disk_percent": 50,
            "mem_percent": 10,
            "cert_days_left": 100,
            "failed_units": 0,
        }
        self.notifications.clear()
        self.assertEqual(watchdog.check_once(), [])
        self.assertEqual(
            self.notifications, [f"Проблема устранена: {mem_msg}"]
        )
        self.assertEqual(watchdog._active, {})

    def test_reappearing_issue_alerts_again(self):
        watchdog, collector = self.make({"disk_percent": 95})
        disk_msg = "На основном сервере диск занят на 95%."
        watchdog.check_once()
        collector.health = {"disk_percent": 10}
        watchdog.check_once()
        self.notifications.clear()
        collector.health = {"disk_percent": 95}
        self.assertEqual(watchdog.check_once(), [disk_msg])
        self.assertEqual(self.notifications, [disk_msg])

    def test_collector_error_keeps_state_and_returns_empty(self):
        watchdog, collector = self.make({"disk_percent": 95})
        watchdog.check_once()
        collector.error = RuntimeError("boom")
        self.notifications.clear()
        self.assertEqual(watchdog.check_once(), [])
        self.assertEqual(self.notifications, [])
        self.assertEqual(watchdog._active.keys(), {"disk"})

        collector.error = None
        collector.health = {"disk_percent": 10}
        watchdog.check_once()
        self.assertTrue(
            self.notifications
            and self.notifications[0].startswith("Проблема устранена:")
        )

    def test_notify_none_and_notify_exception(self):
        watchdog = HealthWatchdog(
            self.settings, FakeCollector({"disk_percent": 95}), notify=None
        )
        self.assertEqual(
            len(watchdog.check_once()), 1
        )  # no crash without notify

        def bad_notify(text):
            raise RuntimeError("notify failed")

        watchdog2 = HealthWatchdog(
            self.settings,
            FakeCollector({"disk_percent": 95}),
            notify=bad_notify,
        )
        self.assertEqual(len(watchdog2.check_once()), 1)

    def test_snapshot(self):
        watchdog, collector = self.make(
            {"disk_percent": 42, "mem_percent": 31, "failed_units": 0}
        )
        self.assertEqual(
            watchdog.snapshot(),
            "Основной сервер: диск занят на 42%, память на 31%, "
            "сервисов с ошибками нет.",
        )
        collector.error = RuntimeError("down")
        self.assertEqual(
            watchdog.snapshot(), "Состояние сервера сейчас недоступно."
        )

    def test_start_disabled_returns_none(self):
        watchdog = HealthWatchdog(
            self.settings.with_overrides(watchdog_enabled=False),
            FakeCollector({}),
        )
        self.assertIsNone(watchdog.start())
        self.assertIsNone(watchdog._thread)

    def test_start_and_stop_loop(self):
        settings = self.settings.with_overrides(
            watchdog_enabled=True, watchdog_interval=0.01
        )
        collector = FakeCollector({"disk_percent": 10})
        watchdog = HealthWatchdog(
            settings, collector, now_fn=lambda: 1.0
        )
        thread = watchdog.start()
        self.assertIsInstance(thread, threading.Thread)
        self.assertTrue(thread.daemon)

        deadline = time.time() + 2.0
        while collector.calls < 1 and time.time() < deadline:
            time.sleep(0.01)
        self.assertGreaterEqual(collector.calls, 1)

        watchdog.stop()
        self.assertFalse(thread.is_alive())


class FormatHealthLineTests(unittest.TestCase):
    def test_example_line(self):
        self.assertEqual(
            format_health_line(
                {"disk_percent": 42, "mem_percent": 31, "failed_units": 0}
            ),
            "Основной сервер: диск занят на 42%, память на 31%, "
            "сервисов с ошибками нет.",
        )

    def test_whole_float_percentages(self):
        self.assertEqual(
            format_health_line({"disk_percent": 42.0, "mem_percent": 31.0}),
            "Основной сервер: диск занят на 42%, память на 31%.",
        )

    def test_cert_and_failed_units(self):
        self.assertEqual(
            format_health_line(
                {
                    "disk_percent": 42.5,
                    "mem_percent": None,
                    "failed_units": 2,
                    "cert_days_left": 10,
                }
            ),
            "Основной сервер: диск занят на 42.5%, "
            "сервисов с ошибками: 2, "
            "сертификат сайта истекает через 10 дн.",
        )

    def test_nothing_available(self):
        self.assertEqual(
            format_health_line({}), "Данных о состоянии сервера нет."
        )
        self.assertEqual(
            format_health_line(
                {
                    "disk_percent": None,
                    "mem_percent": None,
                    "failed_units": None,
                    "cert_days_left": None,
                }
            ),
            "Данных о состоянии сервера нет.",
        )


class SystemHealthCollectorTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(watchdog_domain="example.test")
        self.collector = SystemHealthCollector(self.settings)

    def test_disk_real_value(self):
        value = self.collector._disk()
        self.assertIsNotNone(value)
        self.assertGreater(value, 0)
        self.assertLessEqual(value, 100)

    def test_disk_error_returns_none(self):
        with patch(
            "matrix_alice.integrations.system.health.shutil.disk_usage",
            side_effect=OSError("no disk"),
        ):
            self.assertIsNone(self.collector._disk())

    def test_memory_from_meminfo(self):
        data = (
            "MemTotal:       1000 kB\n"
            "MemFree:         100 kB\n"
            "MemAvailable:    400 kB\n"
        )
        with patch("builtins.open", mock_open(read_data=data)):
            self.assertEqual(self.collector._memory(), 60.0)

    def test_memory_missing_or_bad_returns_none(self):
        with patch("builtins.open", mock_open(read_data="MemTotal: 1000 kB\n")):
            self.assertIsNone(self.collector._memory())
        with patch("builtins.open", side_effect=OSError("no proc")):
            self.assertIsNone(self.collector._memory())

    def test_uptime(self):
        with patch("builtins.open", mock_open(read_data="12345.5 999.0\n")):
            self.assertEqual(self.collector._uptime(), 12345.5)
        with patch("builtins.open", side_effect=OSError("no proc")):
            self.assertIsNone(self.collector._uptime())

    def test_load(self):
        with patch(
            "matrix_alice.integrations.system.health.os.getloadavg",
            return_value=(0.75, 0.5, 0.25),
        ):
            self.assertEqual(self.collector._load(), 0.75)
        with patch(
            "matrix_alice.integrations.system.health.os.getloadavg",
            side_effect=OSError("no loadavg"),
        ):
            self.assertIsNone(self.collector._load())

    def test_failed_units(self):
        result = SimpleNamespace(
            returncode=0,
            stdout="foo.service loaded failed failed\n"
            "bar.service loaded failed failed\n\n",
        )
        with patch(
            "matrix_alice.integrations.system.health.subprocess.run",
            return_value=result,
        ) as run:
            self.assertEqual(self.collector._failed_units(), 2)
        args, kwargs = run.call_args
        self.assertEqual(
            args[0], ["systemctl", "--failed", "--no-legend", "--plain"]
        )
        self.assertEqual(kwargs["timeout"], 2)
        self.assertTrue(kwargs["capture_output"])
        self.assertTrue(kwargs["text"])

        empty = SimpleNamespace(returncode=0, stdout="")
        with patch(
            "matrix_alice.integrations.system.health.subprocess.run",
            return_value=empty,
        ):
            self.assertEqual(self.collector._failed_units(), 0)

        failed_cmd = SimpleNamespace(returncode=1, stdout="oops\n")
        with patch(
            "matrix_alice.integrations.system.health.subprocess.run",
            return_value=failed_cmd,
        ):
            self.assertIsNone(self.collector._failed_units())

        with patch(
            "matrix_alice.integrations.system.health.subprocess.run",
            side_effect=FileNotFoundError("systemctl"),
        ):
            self.assertIsNone(self.collector._failed_units())

    def test_cert_network_error_returns_none(self):
        with patch(
            "matrix_alice.integrations.system.health.socket.create_connection",
            side_effect=OSError("offline"),
        ):
            self.assertIsNone(self.collector._cert_days_left())

    def test_cert_empty_domain_skips_network(self):
        collector = SystemHealthCollector(
            self.settings.with_overrides(watchdog_domain="")
        )
        with patch(
            "matrix_alice.integrations.system.health.socket.create_connection"
        ) as conn:
            self.assertIsNone(collector._cert_days_left())
        conn.assert_not_called()

    def test_cert_success_parses_not_after(self):
        class FakeTLSSock:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def getpeercert(self):
                return {"notAfter": "Jun  1 12:00:00 2026 GMT"}

        class FakeRawSock:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class FakeContext:
            def __init__(self):
                self.wrapped = None

            def wrap_socket(self, sock, server_hostname=None):
                self.wrapped = (sock, server_hostname)
                return FakeTLSSock()

        context = FakeContext()
        fixed_now = 1_000_000.0
        expected = int(
            math.floor(
                (
                    ssl.cert_time_to_seconds("Jun  1 12:00:00 2026 GMT")
                    - fixed_now
                )
                / 86400
            )
        )
        with patch(
            "matrix_alice.integrations.system.health.ssl.create_default_context",
            return_value=context,
        ), patch(
            "matrix_alice.integrations.system.health.socket.create_connection",
            return_value=FakeRawSock(),
        ) as create_conn, patch(
            "matrix_alice.integrations.system.health.time.time",
            return_value=fixed_now,
        ):
            self.assertEqual(self.collector._cert_days_left(), expected)
        create_conn.assert_called_once_with(
            (self.settings.watchdog_domain, 443), timeout=3
        )
        self.assertEqual(
            context.wrapped[1], self.settings.watchdog_domain
        )

    def test_collect_isolates_failures(self):
        collector = SystemHealthCollector(self.settings)
        collector._disk = lambda: 42.0
        collector._memory = lambda: (_ for _ in ()).throw(
            RuntimeError("mem failed")
        )
        collector._load = lambda: 0.5
        collector._uptime = lambda: 123.0
        collector._failed_units = lambda: 0
        collector._cert_days_left = lambda: 30

        health = collector.collect()
        self.assertEqual(health["disk_percent"], 42.0)
        self.assertIsNone(health["mem_percent"])
        self.assertEqual(health["load_1m"], 0.5)
        self.assertEqual(health["uptime_sec"], 123.0)
        self.assertEqual(health["failed_units"], 0)
        self.assertEqual(health["cert_days_left"], 30)
        self.assertIsInstance(health["checked_at"], float)


if __name__ == "__main__":
    unittest.main()
