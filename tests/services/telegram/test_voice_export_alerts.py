import json
import os
import tempfile
import unittest
from pathlib import Path

from matrix_alice.config import Settings
from matrix_alice.integrations.http import HttpResponse
from matrix_alice.integrations.storage.memory_store import MemoryStore
from matrix_alice.integrations.storage.personal_store import PersonalStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.integrations.storage.telegram_store import TelegramStore
from matrix_alice.services.telegram.alerts import TelegramAlertService
from matrix_alice.services.telegram.export import TelegramExportService
from matrix_alice.services.telegram.policy import TelegramPolicy
from matrix_alice.services.telegram.voice import (
    TelegramVoiceService,
    VoiceError,
    VoiceUnavailable,
)


def json_response(payload, status=200):
    return HttpResponse(
        status=status,
        headers={"content-type": "application/json"},
        body=json.dumps(payload).encode("utf-8"),
    )


class FakePool:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if not self.responses:
            return json_response({"ok": True, "result": True})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeVoiceClient:
    def __init__(self, info=None, content=b"ogg-data", error=None):
        self.info = info if info is not None else {
            "file_path": "voice/a.ogg",
            "file_size": len(content),
        }
        self.content = content
        self.error = error
        self.download_calls = []

    def get_file(self, file_id):
        if self.error:
            raise self.error
        return dict(self.info)

    def download_file(self, path, *, max_bytes=None):
        self.download_calls.append((path, max_bytes))
        if self.error:
            raise self.error
        return self.content


class VoiceTests(unittest.TestCase):
    def settings(self, **overrides):
        base = dict(
            telegram_max_voice_seconds=10,
            telegram_max_upload_mb=1,
            telegram_stt_provider="",
            telegram_stt_base_url="",
            telegram_stt_model="",
            telegram_stt_api_key="",
            telegram_stt_api_key_path="",
            telegram_tts_provider="",
            telegram_tts_base_url="",
            telegram_tts_model="",
            telegram_tts_api_key="",
            telegram_tts_api_key_path="",
            telegram_tts_folder_id="",
        )
        base.update(overrides)
        return Settings(**base)

    def test_download_voice_limits_and_errors(self):
        client = FakeVoiceClient()
        svc = TelegramVoiceService(self.settings(), client=client, pool=FakePool())
        content, mime = svc.download_voice(
            {"file_id": "f1", "duration": 5, "mime_type": "audio/ogg"}
        )
        self.assertEqual(content, b"ogg-data")
        self.assertEqual(mime, "audio/ogg")
        self.assertEqual(client.download_calls, [("voice/a.ogg", 1024 * 1024)])
        with self.assertRaises(VoiceError):
            svc.download_voice({"file_id": "f1", "duration": 11})
        with self.assertRaises(VoiceError):
            svc.download_voice({"duration": 2})
        with self.assertRaises(VoiceError):
            svc.download_voice("bad")
        no_client = TelegramVoiceService(self.settings(), client=None)
        with self.assertRaises(VoiceUnavailable):
            no_client.download_voice({"file_id": "f1"})

        big = FakeVoiceClient(info={"file_path": "x", "file_size": 2 * 1024 * 1024})
        with self.assertRaises(VoiceError):
            TelegramVoiceService(
                self.settings(), client=big, pool=FakePool()
            ).download_voice({"file_id": "f1"})
        no_path = FakeVoiceClient(info={})
        with self.assertRaises(VoiceError):
            TelegramVoiceService(
                self.settings(), client=no_path, pool=FakePool()
            ).download_voice({"file_id": "f1"})
        empty = FakeVoiceClient(content=b"")
        with self.assertRaises(VoiceError):
            TelegramVoiceService(
                self.settings(), client=empty, pool=FakePool()
            ).download_voice({"file_id": "f1"})
        failing = FakeVoiceClient(error=RuntimeError("boom"))
        with self.assertRaises(VoiceError):
            TelegramVoiceService(
                self.settings(), client=failing, pool=FakePool()
            ).download_voice({"file_id": "f1"})

    def test_transcribe_injected_and_provider_paths(self):
        svc = TelegramVoiceService(
            self.settings(), stt_fn=lambda content, name: {"text": "привет"}
        )
        self.assertTrue(svc.stt_configured)
        self.assertEqual(svc.transcribe_bytes(b"x", "a.ogg", "audio/ogg"), "привет")
        with self.assertRaises(VoiceError):
            svc.transcribe_bytes(b"")
        bad_fn = TelegramVoiceService(
            self.settings(), stt_fn=lambda c, n: (_ for _ in ()).throw(RuntimeError("x"))
        )
        with self.assertRaises(VoiceUnavailable):
            bad_fn.transcribe_bytes(b"x")
        with self.assertRaises(VoiceUnavailable):
            TelegramVoiceService(self.settings()).transcribe_bytes(b"x")

        # OpenAI-like multipart STT
        pool = FakePool([json_response({"text": " hello world "})])
        settings = self.settings(
            telegram_stt_provider="whisper",
            telegram_stt_base_url="https://stt.example/v1",
            telegram_stt_api_key="key-1",
        )
        svc2 = TelegramVoiceService(settings, pool=pool)
        self.assertEqual(svc2.transcribe_bytes(b"abc", "v.ogg", "audio/ogg"), "hello world")
        call = pool.calls[0]
        self.assertEqual(call[1], "https://stt.example/v1/audio/transcriptions")
        self.assertEqual(call[2]["headers"]["Authorization"], "Bearer key-1")
        self.assertIn(b"multipart/form-data", call[2]["headers"]["Content-Type"].encode())

        # Yandex STT raw text response
        pool2 = FakePool([
            HttpResponse(status=200, headers={}, body=b"  transcribed  ")
        ])
        ysettings = self.settings(
            telegram_stt_provider="yandex",
            telegram_stt_api_key="yc",
        )
        svc3 = TelegramVoiceService(ysettings, pool=pool2)
        self.assertEqual(svc3.transcribe_bytes(b"abc", "v.ogg", "audio/ogg"), "transcribed")
        self.assertIn("speech/v1/stt:recognize", pool2.calls[0][1])
        self.assertIn("lang=ru-RU", pool2.calls[0][1])

        # Error paths
        pool3 = FakePool([HttpResponse(status=500, headers={}, body=b"no")])
        svc4 = TelegramVoiceService(
            self.settings(
                telegram_stt_provider="openai",
                telegram_stt_base_url="https://x",
                telegram_stt_api_key="k",
            ),
            pool=pool3,
        )
        with self.assertRaises(VoiceUnavailable):
            svc4.transcribe_bytes(b"abc")
        with self.assertRaises(VoiceUnavailable):
            TelegramVoiceService(self.settings(telegram_stt_provider="openai"), pool=FakePool()).transcribe_bytes(b"abc")
        with self.assertRaises(VoiceUnavailable):
            TelegramVoiceService(self.settings(telegram_stt_provider="yandex"), pool=FakePool()).transcribe_bytes(b"abc")
        nokey = TelegramVoiceService(
            self.settings(
                telegram_stt_provider="openai",
                telegram_stt_base_url="https://x",
            ),
            pool=FakePool(),
        )
        with self.assertRaises(VoiceUnavailable):
            nokey.transcribe_bytes(b"abc")

    def test_transcribe_voice_names_file_by_mime(self):
        client = FakeVoiceClient(
            info={"file_path": "v.mp3", "file_size": 3}, content=b"abc"
        )
        seen = []

        def stt(content, filename):
            seen.append(filename)
            return "ok"

        svc = TelegramVoiceService(self.settings(), client=client, stt_fn=stt)
        self.assertEqual(
            svc.transcribe_voice(
                {"file_id": "f", "mime_type": "audio/mpeg", "duration": 3}
            ),
            "ok",
        )
        self.assertEqual(seen, ["voice.mp3"])

    def test_synthesize_injected_and_http(self):
        svc = TelegramVoiceService(
            self.settings(), tts_fn=lambda text: {"audio": b"OggS", "duration": 2}
        )
        self.assertTrue(svc.tts_configured)
        content, mime, duration = svc.synthesize("hi")
        self.assertEqual(content, b"OggS")
        self.assertEqual(duration, 2)
        payload = svc.synthesize_voice("hi")
        self.assertEqual(payload["filename"], "reply.ogg")
        self.assertEqual(payload["duration"], 2)
        self.assertEqual(
            TelegramVoiceService(
                self.settings(), tts_fn=lambda t: b"raw"
            ).synthesize("x")[0],
            b"raw",
        )
        with self.assertRaises(VoiceError):
            svc.synthesize(" ")
        with self.assertRaises(VoiceUnavailable):
            TelegramVoiceService(
                self.settings(), tts_fn=lambda t: "bad"
            ).synthesize("x")
        with self.assertRaises(VoiceUnavailable):
            TelegramVoiceService(self.settings()).synthesize("x")

        pool = FakePool([HttpResponse(status=200, headers={}, body=b"AUDIO")])
        settings = self.settings(
            telegram_tts_provider="openai",
            telegram_tts_base_url="https://tts.example/v1",
            telegram_tts_api_key="k",
            telegram_tts_voice="nova",
        )
        svc2 = TelegramVoiceService(settings, pool=pool)
        content, mime, duration = svc2.synthesize("hello")
        self.assertEqual(content, b"AUDIO")
        self.assertEqual(mime, "audio/ogg")
        body = json.loads(pool.calls[0][2]["body"])
        self.assertEqual(body["voice"], "nova")
        self.assertEqual(body["input"], "hello")
        self.assertIn("/audio/speech", pool.calls[0][1])

        ypool = FakePool([HttpResponse(status=200, headers={}, body=b"OGG")])
        ysvc = TelegramVoiceService(
            self.settings(
                telegram_tts_provider="yandex",
                telegram_tts_api_key="yc",
                telegram_tts_folder_id="folder",
            ),
            pool=ypool,
        )
        self.assertEqual(ysvc.synthesize("hello")[0], b"OGG")
        self.assertIn("speech/v1/tts:synthesize", ypool.calls[0][1])
        self.assertIn(b"folderId=folder", ypool.calls[0][2]["body"])

        with self.assertRaises(VoiceUnavailable):
            TelegramVoiceService(
                self.settings(telegram_tts_provider="openai"), pool=FakePool()
            ).synthesize("x")

    def test_extract_text_helper(self):
        self.assertEqual(TelegramVoiceService._extract_text({"transcript": "x"}), "x")
        self.assertEqual(TelegramVoiceService._extract_text(" y "), "y")
        with self.assertRaises(VoiceUnavailable):
            TelegramVoiceService._extract_text({"text": ""})
        with self.assertRaises(VoiceUnavailable):
            TelegramVoiceService._extract_text(123)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = SqliteDatabase(":memory:")
        self.addCleanup(self.db.close)
        self.memory_store = MemoryStore(self.db)
        self.personal_store = PersonalStore(self.db)
        self.export_dir = os.path.join(self.tmp.name, "exports")
        self.now = 1_100_000.0
        self.settings = Settings(
            telegram_export_dir=self.export_dir,
            telegram_export_ttl_seconds=3600,
            telegram_export_max_messages=10,
        )
        self.svc = TelegramExportService(
            self.settings,
            memory_store=self.memory_store,
            personal_store=self.personal_store,
            now_fn=lambda: self.now,
        )
        uid = "u1"
        self.memory_store.add_fact(uid, "Люблю чай sk-secret123456789")
        self.memory_store.add_summary(uid, "Краткая сводка")
        self.memory_store.add_transcript(uid, "user", "Привет", "telegram")
        self.memory_store.add_transcript(
            uid, "assistant", "Токен 123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef", "telegram"
        )
        self.personal_store.add_note(uid, "Заметка про отпуск")
        self.personal_store.add_todo(uid, "Сделать отчёт")
        self.personal_store.add_reminder(uid, "Позвонить", "once", self.now + 100)
        # Insert an old transcript directly for day filtering.
        self.db.execute(
            "INSERT INTO transcript (user_id, role, content, transport, ts) "
            "VALUES (?, ?, ?, ?, ?)",
            (uid, "user", "старое сообщение", "telegram", 100.0),
        )

    def test_collect_and_render_all_formats_with_redaction(self):
        result = self.svc.export("u1", kind="all", fmt="json")
        self.assertEqual(result["format"], "json")
        self.assertEqual(result["mime_type"], "application/json")
        self.assertTrue(result["filename"].endswith(".json"))
        self.assertIn("фактов: 1", result["caption"])
        self.assertGreater(result["bytes"], 10)
        text = result["content"].decode("utf-8")
        data = json.loads(text)
        self.assertEqual(data["kind"], "all")
        self.assertIn("Люблю чай", text)
        self.assertIn("[REDACTED]", text)
        self.assertNotIn("sk-secret123456789", text)
        self.assertNotIn("123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef", text)
        self.assertEqual(len(data["dialogue"]), 3)
        self.assertEqual(len(data["notes"]), 1)
        self.assertEqual(len(data["todos"]), 1)
        self.assertEqual(len(data["reminders"]), 1)
        self.assertEqual(len(data["facts"]), 1)
        self.assertEqual(len(data["summaries"]), 1)

        md = self.svc.export("u1", kind="all", fmt="markdown")
        self.assertEqual(md["mime_type"], "text/markdown")
        self.assertTrue(md["filename"].endswith(".md"))
        md_text = md["content"].decode()
        self.assertIn("# Экспорт Matrix Alice", md_text)
        self.assertIn("## Заметки", md_text)
        self.assertIn("Сделать отчёт [ ]", md_text)
        self.assertNotIn("sk-secret", md_text)

        csv_result = self.svc.export("u1", kind="notes", fmt="csv")
        self.assertEqual(csv_result["mime_type"], "text/csv")
        self.assertTrue(csv_result["filename"].endswith(".csv"))
        csv_text = csv_result["content"].decode()
        self.assertIn("section,id,time,role,text", csv_text)
        self.assertIn("notes", csv_text)
        self.assertIn("Заметка про отпуск", csv_text)
        self.assertNotIn("sk-secret", csv_text)

    def test_kind_and_days_filters_and_invalid_values(self):
        recent = json.loads(
            self.svc.export("u1", kind="dialogue", fmt="json", days=1)["content"]
        )
        contents = [item["content"] for item in recent["dialogue"]]
        self.assertNotIn("старое сообщение", contents)
        self.assertIn("Привет", contents)
        older = json.loads(
            self.svc.export("u1", kind="dialogue", fmt="json", days=10000)["content"]
        )
        self.assertIn("старое сообщение", [i["content"] for i in older["dialogue"]])
        notes_only = json.loads(
            self.svc.export("u1", kind="notes", fmt="json")["content"]
        )
        self.assertNotIn("dialogue", notes_only)
        self.assertIn("notes", notes_only)
        mem_only = json.loads(
            self.svc.export("u1", kind="memory", fmt="json")["content"]
        )
        self.assertIn("facts", mem_only)
        self.assertNotIn("notes", mem_only)
        normalized = self.svc.export("u1", kind="weird", fmt="weird")
        self.assertEqual(normalized["kind"], "all")
        self.assertEqual(normalized["format"], "md")
        self.assertEqual(
            self.svc.export("u1", kind="all", fmt="md", days="bad")["kind"], "all"
        )

    def test_missing_stores_and_cleanup_old_exports(self):
        svc = TelegramExportService(self.settings, now_fn=lambda: self.now)
        result = svc.export("u1", kind="all", fmt="md")
        self.assertIn("Экспорт Matrix Alice", result["content"].decode())
        os.makedirs(self.export_dir, exist_ok=True)
        old_path = Path(self.export_dir) / "old.md"
        old_path.write_text("old")
        os.utime(old_path, (self.now - 10_000, self.now - 10_000))
        fresh = Path(self.export_dir) / "fresh.md"
        fresh.write_text("fresh")
        os.utime(fresh, (self.now - 10, self.now - 10))
        self.svc.export("u1", kind="memory", fmt="md")
        self.assertFalse(old_path.exists())
        self.assertTrue(fresh.exists())

    def test_render_redacts_nested_strings(self):
        text, mime = self.svc.render(
            {"kind": "manual", "custom": ["secret sk-abcdef123456"]},
            "json",
        )
        self.assertEqual(mime, "application/json")
        self.assertNotIn("sk-abcdef123456", text)
        self.assertIn("[REDACTED]", text)

    def test_max_messages_limit_applies_to_transcript(self):
        for index in range(20):
            self.memory_store.add_transcript("u2", "user", f"msg {index}", "telegram")
        result = json.loads(
            self.svc.export("u2", kind="dialogue", fmt="json")["content"]
        )
        self.assertLessEqual(len(result["dialogue"]), 10)


class AlertTests(unittest.TestCase):
    def setUp(self):
        self.clock = [1000.0]
        self.db = SqliteDatabase(":memory:")
        self.addCleanup(self.db.close)
        self.store = TelegramStore(self.db, now_fn=lambda: self.clock[0])
        self.sent = []

        def send(chat_id, text, **kwargs):
            self.sent.append((chat_id, text, kwargs))
            return True

        self.settings = Settings(
            telegram_alert_chat_id="-1001",
            telegram_chat_id="42",
            telegram_alert_mute_minutes=15,
        )
        self.policy = TelegramPolicy(
            self.settings, store=self.store, now_fn=lambda: self.clock[0]
        )
        self.alerts = TelegramAlertService(
            self.settings,
            store=self.store,
            send_fn=send,
            policy=self.policy,
            now_fn=lambda: self.clock[0],
            dedupe_seconds=100,
        )

    def test_raise_dedupe_and_recovery(self):
        self.assertTrue(self.alerts.raise_alert("disk", "Диск заполнен", severity="warn"))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0], "-1001")
        self.assertIn("buttons", self.sent[0][2])
        # Duplicate suppressed
        self.assertFalse(self.alerts.raise_alert("disk", "Диск заполнен", severity="warn"))
        self.assertEqual(len(self.sent), 1)
        # Changed message sends again
        self.assertTrue(self.alerts.raise_alert("disk", "Диск заполнен 95%", severity="warn"))
        self.assertEqual(len(self.sent), 2)
        # After window same message re-sends
        self.clock[0] += 101
        self.assertTrue(self.alerts.raise_alert("disk", "Диск заполнен 95%", severity="warn"))
        self.assertEqual(len(self.sent), 3)
        # force ignores dedupe
        self.assertTrue(
            self.alerts.raise_alert("disk", "Диск заполнен 95%", severity="warn", force=True)
        )
        self.assertEqual(len(self.sent), 4)
        status = self.alerts.status()
        self.assertEqual(status["active_count"], 1)
        self.assertFalse(status["muted"])
        self.assertTrue(self.alerts.resolve("disk", "Диск освобождён"))
        self.assertFalse(self.alerts.resolve("disk", "Диск освобождён"))
        self.assertEqual(len(self.sent), 5)
        self.assertEqual(self.sent[-1][1], "Диск освобождён")
        self.assertEqual(self.alerts.status()["active_count"], 0)
        self.assertFalse(self.alerts.resolve("disk"))

    def test_mute_unmute_and_policy_gating(self):
        until = self.alerts.mute(10)
        self.assertEqual(until, 1600.0)
        self.assertTrue(self.alerts.is_muted())
        self.assertFalse(self.alerts.raise_alert("k", "msg"))
        self.assertTrue(self.alerts.raise_alert("k", "crit", critical=True))
        self.clock[0] = 1601.0
        self.assertFalse(self.alerts.is_muted())
        self.alerts.mute(10)
        self.alerts.unmute()
        self.assertFalse(self.alerts.is_muted())

        self.store.upsert_chat("-1001")
        self.store.set_notifications_enabled("-1001", False)
        self.assertFalse(self.alerts.raise_alert("k2", "msg"))
        self.store.set_notifications_enabled("-1001", True)
        self.store.set_quiet_hours("-1001", "00:00", "23:59")
        self.assertFalse(self.alerts.raise_alert("k3", "msg"))
        self.assertTrue(self.alerts.raise_alert("k3", "crit", critical=True))
        self.store.set_muted_until("-1001", 0)
        self.store.set_quiet_hours("-1001", "", "")
        self.assertTrue(self.alerts.send_test(chat_id="-1001"))
        self.assertIn("Тестовое уведомление", self.sent[-1][1])

    def test_handle_issues_resolves_disappeared(self):
        issues = [("disk", "Диск заполнен"), ("mem", "Память заполнена")]
        sent = self.alerts.handle_issues(issues, source="health")
        self.assertEqual(len(sent), 2)
        self.assertEqual(self.alerts.status()["active_count"], 2)
        self.assertEqual(self.alerts.handle_issues(issues, source="health"), [])
        self.assertEqual(self.alerts.status()["active_count"], 2)
        # Only disk remains; mem should be resolved.
        self.alerts.handle_issues([("disk", "Диск заполнен")], source="health")
        self.assertEqual(self.alerts.status()["active_count"], 1)
        texts = [item[1] for item in self.sent]
        self.assertIn("Проблема устранена: Память заполнена", texts)

    def test_evaluate_runtime_covers_components_outbox_compaction(self):
        issues = self.alerts.evaluate_runtime(
            components={
                "opencode": {"status": "degraded"},
                "telegram": {"state": "open"},
                "storage": {"status": "ok"},
            },
            outbox_stats={"pending": 55, "failed": 2},
            session_stats={"consecutive_failures": 2},
        )
        self.assertEqual(len(issues), 5)
        self.assertEqual(self.alerts.status()["active_count"], 5)
        self.assertEqual(
            self.alerts.evaluate_runtime(components={"storage": {"status": "ok"}}),
            [],
        )
        self.assertEqual(self.alerts.status()["active_count"], 0)

    def test_send_failure_does_not_mark_active_and_memory_mode(self):
        calls = []

        def fail(chat_id, text, **kwargs):
            calls.append((chat_id, text))
            return False

        svc = TelegramAlertService(
            Settings(telegram_alert_chat_id="1"),
            store=None,
            send_fn=fail,
            now_fn=lambda: self.clock[0],
        )
        self.assertFalse(svc.raise_alert("x", "msg"))
        self.assertEqual(svc.status()["active_count"], 0)
        # memory mode active/resolve
        sent = []

        def ok(chat_id, text, **kwargs):
            sent.append(text)
            return True

        mem = TelegramAlertService(
            Settings(telegram_alert_chat_id="1"),
            store=None,
            send_fn=ok,
            now_fn=lambda: self.clock[0],
        )
        self.assertTrue(mem.raise_alert("y", "problem"))
        self.assertEqual(mem.status()["active_count"], 1)
        self.assertTrue(mem.resolve("y", "fixed"))
        self.assertEqual(mem.status()["active_count"], 0)
        self.assertEqual(len(sent), 2)
        self.assertTrue(mem.mute(5) > self.clock[0])
        self.assertTrue(mem.is_muted())

    def test_missing_send_fn_and_empty_inputs(self):
        svc = TelegramAlertService(Settings())
        self.assertFalse(svc.raise_alert("", "msg"))
        self.assertFalse(svc.raise_alert("key", ""))
        self.assertFalse(svc.raise_alert("key", "msg"))
        self.assertFalse(svc.notify_watchdog_text(""))
        self.assertFalse(svc.notify_watchdog_text("Диск заполнен"))
        self.assertEqual(svc.status()["active_count"], 0)


if __name__ == "__main__":
    unittest.main()
