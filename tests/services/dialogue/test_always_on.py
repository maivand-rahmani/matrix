"""Always-on desired-mode service tests (stdlib unittest only)."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from matrix_alice.integrations.storage import ConfigStore, SqliteDatabase
from matrix_alice.services.config import ConfigError, ConfigService
from matrix_alice.services.dialogue.always_on import MODE_KEY, AlwaysOnService


class RecordingAudit:
    def __init__(self, on_record=None):
        self.calls = []
        self.on_record = on_record

    def record(self, action, **kwargs):
        if self.on_record is not None:
            self.on_record()
        self.calls.append((action, kwargs))
        return 1


class AlwaysOnTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "matrix.db")

    def make_service(self, *, path=None, audit=None):
        db = SqliteDatabase(path or self.path)
        self.addCleanup(db.close)
        config = ConfigService(ConfigStore(db), audit=audit)
        return AlwaysOnService(config), config, db

    def test_default_status_is_off_with_unknown_unverified_runtime(self):
        service, _, _ = self.make_service()
        status = service.status()
        self.assertEqual(status["mode"], "off")
        self.assertEqual(status["session"], "unknown")
        self.assertEqual(status["runtime"], "unverified")
        self.assertEqual(status["persistence"], "durable")
        self.assertEqual(service.status(), status)

    def test_enable_pause_resume_disable_transitions(self):
        service, _, _ = self.make_service()
        self.assertEqual(service.enable()["mode"], "on")
        self.assertEqual(service.status()["mode"], "on")
        self.assertEqual(service.pause()["mode"], "paused")
        self.assertEqual(service.status()["mode"], "paused")
        self.assertEqual(service.resume()["mode"], "on")
        self.assertEqual(service.status()["mode"], "on")
        self.assertEqual(service.disable()["mode"], "off")
        self.assertEqual(service.status()["mode"], "off")
        for status in (
            service.enable(),
            service.pause(),
            service.resume(),
            service.disable(),
        ):
            self.assertEqual(status["session"], "unknown")
            self.assertEqual(status["runtime"], "unverified")

    def test_pause_and_resume_from_off_do_not_enable(self):
        service, config, _ = self.make_service()
        with self.assertRaises(ConfigError):
            service.pause()
        self.assertEqual(service.status()["mode"], "off")
        self.assertIsNone(config.store.get(MODE_KEY, None))
        with self.assertRaises(ConfigError):
            service.resume()
        self.assertEqual(service.status()["mode"], "off")
        self.assertIsNone(config.store.get(MODE_KEY, None))

    def test_disable_wins_and_later_resume_or_pause_do_not_reenable(self):
        service, _, _ = self.make_service()
        service.enable()
        service.pause()
        self.assertEqual(service.disable()["mode"], "off")
        with self.assertRaises(ConfigError):
            service.resume()
        with self.assertRaises(ConfigError):
            service.pause()
        self.assertEqual(service.status()["mode"], "off")
        # Only an explicit enable can turn it on again.
        self.assertEqual(service.enable()["mode"], "on")

    def test_two_connections_and_restart_see_persisted_mode(self):
        first, _, first_db = self.make_service()
        first.enable()
        second, _, second_db = self.make_service()
        self.assertEqual(second.status()["mode"], "on")
        second.pause()
        self.assertEqual(first.status()["mode"], "paused")
        first_db.close()
        second_db.close()

        restarted, _, _ = self.make_service()
        self.assertEqual(restarted.status()["mode"], "paused")
        self.assertEqual(restarted.resume()["mode"], "on")

    def test_degraded_memory_store_is_refused(self):
        service = AlwaysOnService(ConfigService())
        for call in (
            service.status,
            service.enable,
            service.disable,
            service.pause,
            service.resume,
        ):
            with self.assertRaises(ConfigError):
                call()
        self.assertEqual(service.config.store.data, {})

    def test_in_memory_sqlite_is_refused_as_not_durable(self):
        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        service = AlwaysOnService(ConfigService(ConfigStore(db)))
        for call in (
            service.status,
            service.enable,
            service.disable,
            service.pause,
            service.resume,
        ):
            with self.assertRaises(ConfigError):
                call()
        self.assertIsNone(
            db.query_one(
                "SELECT value FROM matrix_config WHERE key = ?", (MODE_KEY,)
            )
        )

    def test_read_error_fails_closed_even_though_config_get_swallows_it(self):
        service, config, db = self.make_service()
        db.close()
        # ConfigService.get itself returns the default and hides the failure.
        self.assertEqual(config.get(MODE_KEY, "off"), "off")
        with self.assertRaises(ConfigError):
            service.status()
        with self.assertRaises(ConfigError):
            service.enable()
        with self.assertRaises(ConfigError):
            service.disable()
        check = SqliteDatabase(self.path)
        self.addCleanup(check.close)
        self.assertIsNone(ConfigStore(check).get(MODE_KEY, None))

    def test_write_error_reports_unavailable_and_leaves_state_off(self):
        service, _, db = self.make_service()
        db.execute(
            "CREATE TRIGGER block_config_write BEFORE INSERT ON matrix_config "
            "BEGIN SELECT RAISE(ABORT, 'blocked'); END"
        )
        with self.assertRaises(ConfigError):
            service.enable()
        db.execute("DROP TRIGGER block_config_write")
        self.assertIsNone(ConfigStore(db).get(MODE_KEY, None))
        self.assertEqual(service.status()["mode"], "off")

    def test_unknown_saved_mode_fails_closed(self):
        service, config, db = self.make_service()
        config.store.set(MODE_KEY, "active")
        with self.assertRaises(ConfigError):
            service.status()
        with self.assertRaises(ConfigError):
            service.enable()
        self.assertEqual(config.store.get(MODE_KEY, None), "active")

    def test_malformed_stored_json_fails_closed(self):
        service, _, db = self.make_service()
        db.execute(
            "INSERT INTO matrix_config (key, value, updated_at) VALUES (?, ?, ?)",
            (MODE_KEY, "{broken", 1.0),
        )
        with self.assertRaises(ConfigError):
            service.status()
        with self.assertRaises(ConfigError):
            service.enable()
        with self.assertRaises(ConfigError):
            service.pause()
        with self.assertRaises(ConfigError):
            service.resume()
        with self.assertRaises(ConfigError):
            service.disable()
        row = db.query_one(
            "SELECT value FROM matrix_config WHERE key = ?", (MODE_KEY,)
        )
        self.assertEqual(row["value"], "{broken")

    def test_audit_records_config_set_after_commit_with_actor(self):
        seen_modes = []

        def peek_committed():
            check = SqliteDatabase(self.path)
            try:
                row = check.query_one(
                    "SELECT value FROM matrix_config WHERE key = ?", (MODE_KEY,)
                )
                seen_modes.append(
                    json.loads(row["value"]) if row is not None else None
                )
            finally:
                check.close()

        audit = RecordingAudit(peek_committed)
        service, _, _ = self.make_service(audit=audit)
        service.enable(actor="tg:42")
        self.assertEqual(seen_modes, ["on"])
        self.assertEqual(audit.calls[-1][0], "config_set")
        self.assertEqual(audit.calls[-1][1]["user_id"], "tg:42")
        self.assertEqual(audit.calls[-1][1]["channel"], "config")
        self.assertEqual(audit.calls[-1][1]["summary"], MODE_KEY)
        service.disable()
        self.assertEqual(seen_modes[-1], "off")
        self.assertEqual(audit.calls[-1][1]["user_id"], "cli")
        count = len(audit.calls)
        with self.assertRaises(ConfigError):
            service.resume(actor="cli")
        self.assertEqual(len(audit.calls), count)

    def test_concurrent_resume_and_disable_always_end_off(self):
        resume_service, _, _ = self.make_service()
        disable_service, _, _ = self.make_service()
        for _ in range(10):
            resume_service.enable()
            resume_service.pause()
            barrier = threading.Barrier(2)
            errors = []

            def resume():
                barrier.wait(timeout=5)
                try:
                    resume_service.resume()
                except ConfigError as exc:
                    errors.append(("resume", exc))

            def disable():
                barrier.wait(timeout=5)
                try:
                    disable_service.disable()
                except ConfigError as exc:
                    errors.append(("disable", exc))

            threads = [
                threading.Thread(target=resume),
                threading.Thread(target=disable),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=5)
                self.assertFalse(thread.is_alive())
            self.assertTrue(all(kind == "resume" for kind, _ in errors), errors)
            self.assertLessEqual(len(errors), 1)
            self.assertEqual(resume_service.status()["mode"], "off")
            self.assertEqual(disable_service.status()["mode"], "off")

    def test_separate_process_sees_and_changes_persisted_mode(self):
        service, _, _ = self.make_service()
        service.enable()
        root = Path(__file__).resolve().parents[3]
        env = dict(os.environ)
        src = str(root / "src")
        env["PYTHONPATH"] = src + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
        )
        code = (
            "import sys\n"
            "from matrix_alice.integrations.storage import ConfigStore, SqliteDatabase\n"
            "from matrix_alice.services.config import ConfigService\n"
            "from matrix_alice.services.dialogue.always_on import AlwaysOnService\n"
            "db = SqliteDatabase(sys.argv[1])\n"
            "service = AlwaysOnService(ConfigService(ConfigStore(db)))\n"
            "assert service.status()['mode'] == 'on'\n"
            "service.pause()\n"
            "print(service.status()['mode'])\n"
            "db.close()\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, self.path],
            env=env,
            text=True,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "paused")
        self.assertEqual(service.status()["mode"], "paused")


if __name__ == "__main__":
    unittest.main()
