import dataclasses
import json
import os
import tempfile
import unittest
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from matrix_alice.config import Settings
from matrix_alice.core.dialogue import answers
from matrix_alice.core.telegram.models import TelegramContext, TelegramReply
from matrix_alice.core.telegram.settings import SETTING_KEYS
from matrix_alice.integrations.storage.memory_store import MemoryStore
from matrix_alice.integrations.storage.personal_store import PersonalStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.integrations.storage.telegram_store import TelegramStore
from matrix_alice.services.dialogue.state import UserRegistry
from matrix_alice.services.personal.digest import DigestService
from matrix_alice.services.telegram.actions import TelegramActionService
from matrix_alice.services.telegram.alerts import TelegramAlertService
from matrix_alice.services.telegram.commands import TelegramCommandRouter
from matrix_alice.services.telegram.export import TelegramExportService
from matrix_alice.services.telegram.policy import TelegramPolicy
from matrix_alice.services.telegram.templates import TemplateService

TZ = "Europe/Moscow"
NOW_DT = datetime(2026, 12, 29, 10, 0, tzinfo=ZoneInfo(TZ))
NOW = NOW_DT.timestamp()
UID = "tg:100"


class FakeSpoken:
    def __init__(self, text):
        self.text = text


class FakeConversation:
    def __init__(self):
        self.requests = []
        self.replies = []

    def handle_yandex(self, request):
        self.requests.append(request)
        if self.replies:
            return FakeSpoken(self.replies.pop(0))
        return FakeSpoken("Ответ ассистента")


class FakeOpencode:
    circuit_state = "ok"

    def __init__(self):
        self.sessions = []
        self.interrupted = []
        self.compacted = []

    def get_session(self, sid):
        return {"id": sid}

    def list_sessions(self, limit=100):
        return list(self.sessions)

    def interrupt(self, sid):
        self.interrupted.append(sid)
        return True

    def compact_session(self, sid):
        self.compacted.append(sid)
        return True

    def delete_session(self, sid):
        return True


class FakeMonitor:
    def __init__(self):
        self.active = []
        self.recent = []

    def snapshot(self):
        return self.active, self.recent, {s.get("id") for s in self.active}


class FakeJobs:
    def __init__(self):
        self.active_items = []
        self.recent_items = []
        self.results = {}

    def active(self, uid):
        return list(self.active_items)

    def recent(self, uid, limit=5):
        return list(self.recent_items)[:limit]

    def format_result(self, job_id, uid):
        return self.results.get(str(job_id), "")

    def count(self, status=""):
        return 0


class FakeVoice:
    def __init__(self, transcript="голосовой текст"):
        self.transcript = transcript
        self.stt_configured = True
        self.tts_configured = True
        self.tts_calls = []

    def transcribe_voice(self, voice):
        return self.transcript

    def synthesize_voice(self, text):
        self.tts_calls.append(text)
        return {
            "filename": "reply.ogg",
            "content": b"OggS",
            "mime_type": "audio/ogg",
            "duration": 3,
        }


class FakeSettingsService:
    def __init__(self):
        self.values = {}
        self.calls = []

    def set_setting(self, key, value, **kwargs):
        self.calls.append(("set", key, value, kwargs))
        self.values[key] = str(value)
        return str(value)

    def reset_setting(self, key, **kwargs):
        self.calls.append(("reset", key, kwargs))
        self.values.pop(key, None)

    def effective_setting(self, key, **kwargs):
        if key in self.values:
            return self.values[key], "chat"
        if key == "voice_replies":
            return "off", "global"
        return "", "global"

    def snapshot(self, **kwargs):
        return {
            key: {
                "value": self.values.get(key, ""),
                "source": "chat" if key in self.values else "global",
            }
            for key in SETTING_KEYS
        }

    def apply_to_state(self, state):
        return None

    def find_agents(self, query=""):
        return [
            {"id": "builder", "name": "Builder", "description": "Builds"},
            {"id": "designer", "name": "Designer", "description": "Designs"},
        ]

    def validate_agent(self, agent_id, allow_hidden=False):
        return str(agent_id)

    def apply_to_session(self, state, key, value):
        return {"applied": False, "deferred": False, "message": "Применится позже."}

    def _global_value(self, key):
        return ""

    def validate_agent_model(self, value):
        return SimpleNamespace(key=str(value))

    def validate_direct_model(self, value):
        return SimpleNamespace(key=str(value))

    def find_models(self, provider="", kind="agent"):
        if kind == "direct":
            return [
                {"key": "deepseek", "provider": "direct", "variants": ["low", "high"]}
            ]
        return [
            {"key": "p/m", "provider": "p", "variants": ["low", "high"]},
            {"key": "p/n", "provider": "p", "variants": []},
        ]


class FakeRouterClient:
    def __init__(self):
        self.actions = []
        self.downloads = []

    def send_chat_action(self, chat_id, action):
        self.actions.append((chat_id, action))

    def get_file(self, file_id):
        return {"file_path": "doc/a.txt", "file_size": 5}

    def download_file(self, file_path, max_bytes=None):
        self.downloads.append((file_path, max_bytes))
        return b"hello"


class FakeSpeaker:
    def __init__(self):
        self.commands = []
        self.works = True

    def command(self, text):
        self.commands.append(text)
        return self.works


class RouterFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = [NOW]
        self.db = SqliteDatabase(":memory:")
        self.addCleanup(self.db.close)
        self.telegram_store = TelegramStore(
            self.db, now_fn=lambda: self.clock[0]
        )
        self.personal_store = PersonalStore(self.db)
        self.memory_store = MemoryStore(self.db)
        self.log_path = os.path.join(self.tmp.name, "matrix.log")
        with open(self.log_path, "w", encoding="utf-8") as fh:
            fh.write("boot ok\nrequest ok\n")

        self.settings = Settings(
            user_timezone=TZ,
            telegram_owner_user_ids="100",
            telegram_allowed_user_ids="",
            telegram_access_mode="allowlist",
            telegram_bot_username="alice_bot",
            telegram_alert_chat_id="100",
            telegram_alert_mute_minutes=60,
            telegram_media_dir=os.path.join(self.tmp.name, "media"),
            telegram_export_dir=os.path.join(self.tmp.name, "exports"),
            matrix_log_path=self.log_path,
            telegram_voice_replies_default="off",
            telegram_command_log_enabled=True,
        )
        self.opencode = FakeOpencode()
        self.policy = TelegramPolicy(
            self.settings,
            self.telegram_store,
            now_fn=lambda: self.clock[0],
        )
        self.actions = TelegramActionService(
            self.telegram_store, now_fn=lambda: self.clock[0]
        )
        self.templates = TemplateService(self.telegram_store)
        self.voice = FakeVoice()
        self.conversation = FakeConversation()
        self.registry = UserRegistry(self.opencode, self.settings)
        self.monitor = FakeMonitor()
        self.jobs = FakeJobs()
        self.alerts_sent = []
        self.alerts = TelegramAlertService(
            self.settings,
            store=self.telegram_store,
            send_fn=lambda chat_id, text, **kw: (
                self.alerts_sent.append((chat_id, text, kw)) or True
            ),
            policy=self.policy,
            action_service=self.actions,
            now_fn=lambda: self.clock[0],
        )
        self.exporter = TelegramExportService(
            self.settings,
            memory_store=self.memory_store,
            personal_store=self.personal_store,
            now_fn=lambda: self.clock[0],
        )
        self.digest = DigestService(
            self.personal_store,
            self.settings,
            health_provider=lambda: {"disk_percent": 40, "mem_percent": 50},
            work_monitor=self.monitor,
            jobs=self.jobs,
            alerts=self.alerts,
        )
        self.speaker = FakeSpeaker()
        self.agent_settings = FakeSettingsService()
        self.router_client = FakeRouterClient()
        self.chat_log = []
        self.make_router()

    def make_router(self, **settings_overrides):
        settings = self.settings
        if settings_overrides:
            settings = dataclasses.replace(self.settings, **settings_overrides)
            self.settings = settings
            self.policy = TelegramPolicy(
                settings,
                self.telegram_store,
                now_fn=lambda: self.clock[0],
            )
        self.router = TelegramCommandRouter(
            settings,
            store=self.telegram_store,
            policy=self.policy,
            actions=self.actions,
            agent_settings=self.agent_settings,
            voice=self.voice,
            templates=self.templates,
            exporter=self.exporter,
            speaker=self.speaker,
            alerts=self.alerts,
            conversation=self.conversation,
            registry=self.registry,
            personal_store=self.personal_store,
            memory_store=self.memory_store,
            jobs=self.jobs,
            digest=self.digest,
            monitor=self.monitor,
            opencode=self.opencode,
            client=self.router_client,
            now_fn=lambda: self.clock[0],
        )
        return self.router

    def ctx(self, text="", **overrides):
        base = dict(
            kind="message",
            chat_id="100",
            chat_type="private",
            user_id="100",
            message_id=10,
            text=text,
            surface="telegram_text",
        )
        base.update(overrides)
        return TelegramContext(**base)

    def cmd(self, text, **overrides):
        return self.router.handle(self.ctx(text, **overrides))

    def callback(self, data, **overrides):
        return self.router.handle(
            self.ctx(
                kind="callback",
                callback_id="cb1",
                callback_data=data,
                message_id=20,
                **overrides,
            )
        )


class RouterAccessAndBasicsTests(RouterFixture):
    def test_always_on_console_is_private_owner_only(self):
        from matrix_alice.integrations.storage.config_store import ConfigStore
        from matrix_alice.services.config.service import ConfigService
        from matrix_alice.services.control.console import Console

        db = SqliteDatabase(os.path.join(self.tmp.name, "control.sqlite3"))
        self.addCleanup(db.close)
        self.router.console = Console(config=ConfigService(ConfigStore(db)))
        reply = self.cmd("/matrix alwayson on")
        self.assertIn("настройка on;", reply.text)
        self.assertIn("не запускается", reply.text)
        reply = self.cmd("/matrix alwayson off", chat_type="group")
        self.assertNotIn("настройка off;", reply.text)
        self.assertIn("настройка on;", self.cmd("/matrix alwayson status").text)

    def test_basic_commands_and_menu_help(self):
        reply = self.cmd("/start")
        self.assertIn("Привет", reply.text)
        self.assertEqual(reply.parse_mode, "HTML")
        self.assertTrue(reply.buttons)
        reply = self.cmd("/help")
        self.assertIn("Команды", reply.text)
        self.assertIn("HTML", str(reply.parse_mode))
        reply = self.cmd("/ping")
        self.assertIn("pong", reply.text)
        reply = self.cmd("/version")
        self.assertIn("Matrix Alice", reply.text)
        reply = self.cmd("/whoami")
        self.assertIn("owner", reply.text)
        reply = self.cmd("/profile")
        self.assertIn("Профиль", reply.text)
        reply = self.cmd("/unknown")
        self.assertIn("не найдена", reply.text)
        reply = self.cmd("обычный текст")
        self.assertEqual(reply.text, "Ответ ассистента")
        self.assertEqual(self.conversation.requests[-1].utterance, "обычный текст")

    def test_group_addressing_and_mention(self):
        ignored = self.router.handle(
            self.ctx(
                "привет",
                chat_id="-50",
                chat_type="group",
                user_id="100",
                chat_title="Group",
            )
        )
        self.assertTrue(ignored.suppress_reply)
        self.assertEqual(self.conversation.requests, [])
        reply = self.router.handle(
            self.ctx(
                "@alice_bot статус",
                chat_id="-50",
                chat_type="group",
                user_id="100",
                chat_title="Group",
            )
        )
        self.assertEqual(reply.text, "Ответ ассистента")
        self.assertEqual(len(self.conversation.requests), 1)

    def test_access_control_blocked_and_allowed_user(self):
        self.make_router(
            telegram_allowed_user_ids="100,200",
            telegram_owner_user_ids="100",
        )
        blocked = self.router.handle(
            self.ctx("/ping", chat_id="300", user_id="300")
        )
        self.assertIn("Доступ", blocked.text)
        allowed = self.router.handle(
            self.ctx("/ping", chat_id="200", user_id="200")
        )
        self.assertIn("pong", allowed.text)
        # A stored regular-user role cannot run admin-only commands.
        self.telegram_store.upsert_chat("200", role="user", user_id="200")
        denied = self.router.handle(
            self.ctx("/alerts status", chat_id="200", user_id="200")
        )
        self.assertIn("Недостаточно прав", denied.text)

    def test_rate_limit_message_and_callback(self):
        self.make_router(telegram_rate_limit_per_min=1, telegram_rate_limit_burst=1)
        first = self.cmd("/ping")
        self.assertIn("pong", first.text)
        second = self.cmd("/ping")
        self.assertIn("Слишком много запросов", second.text)
        callback = self.callback("menu")
        self.assertTrue(callback.suppress_reply)
        self.assertIn("Слишком много запросов", callback.toast)

    def test_command_journal_records_redacted_entries(self):
        self.cmd("/ping")
        self.cmd("/templates add note sk-abcdef1234567890")
        rows = self.telegram_store.recent_commands(10)
        commands = [r["command"] for r in rows]
        self.assertIn("/ping", commands)
        self.assertIn("/templates", commands)
        dump = json.dumps(rows, ensure_ascii=False)
        self.assertNotIn("sk-abcdef1234567890", dump)
        self.assertIn("[REDACTED]", dump)

    def test_static_callbacks_and_invalid_callback(self):
        menu = self.callback("menu")
        self.assertEqual(menu.parse_mode, "HTML")
        self.assertTrue(menu.edit_text)
        self.assertEqual(menu.edit_message_id, 20)
        ping = self.callback("cmd:ping")
        self.assertIn("pong", ping.text)
        # A button under a message from an earlier version opens the new screen.
        old = self.callback("widget:status")
        self.assertIn("Сервер", old.text)
        self.assertEqual(old.edit_message_id, 20)
        stale = self.callback("act:bogus")
        self.assertEqual(stale.toast, "Кнопка устарела или уже использована")
        invalid = self.callback("x" * 65)
        self.assertEqual(invalid.toast, "Некорректная кнопка")


class RouterPersonalCommandsTests(RouterFixture):
    def test_tasks_crud_and_action_callbacks(self):
        added = self.cmd("/tasks add Сделать отчёт")
        self.assertIn("добавлена", added.text)
        listed = self.cmd("/tasks list")
        self.assertIn("Сделать отчёт", listed.text)
        self.assertTrue(listed.buttons)
        token = listed.buttons[0][0][1]
        self.assertTrue(token.startswith("act:"))
        done = self.callback(token)
        self.assertIn("Готово", done.toast or "")
        self.assertIn("Список дел пуст", done.text)
        # Deleting via text query
        self.cmd("/tasks add Вторая задача")
        deleted = self.cmd("/tasks del Вторая")
        self.assertIn("Удалено", deleted.text)
        self.cmd("/tasks add Третья")
        self.assertIn("Список дел очищен", self.cmd("/tasks clear").text)

    def test_reminders_add_list_done_delete(self):
        reply = self.cmd("/remind add завтра в 9 позвонить маме")
        self.assertIn("Напоминание", reply.text)
        self.assertIn("позвонить маме", reply.text)
        listed = self.cmd("/remind list")
        self.assertIn("позвонить маме", listed.text)
        self.assertTrue(listed.buttons)
        rid = self.personal_store.list_reminders(UID)[0]["id"]
        done = self.cmd(f"/remind done {rid}")
        self.assertIn("отмечено выполненным", done.text)
        self.cmd("/remind add через час проверить почту")
        second = self.personal_store.list_reminders(UID)[0]["id"]
        deleted = self.cmd(f"/remind del {second}")
        self.assertIn("Удалено", deleted.text)
        self.cmd("/remind add через час третье")
        self.assertIn("Удалено", self.cmd("/remind clear").text)

    def test_notes_crud_search_and_action(self):
        added = self.cmd("/notes add Купить билеты в отпуск")
        self.assertIn("сохранена", added.text)
        nid = self.personal_store.list_notes(UID)[0]["id"]
        shown = self.cmd(f"/notes show {nid}")
        self.assertIn("Купить билеты", shown.text)
        self.assertTrue(shown.buttons)
        edited = self.cmd(f"/notes edit {nid} Купить билеты и отель")
        self.assertIn("обновлена", edited.text)
        listed = self.cmd("/notes list")
        self.assertIn("отель", listed.text)
        search = self.cmd("/search отель")
        self.assertIn("Заметки", search.text)
        token = shown.buttons[0][-1][1]
        deleted = self.callback(token)
        self.assertEqual(deleted.toast, "Удалено")
        self.assertIn("удалена", deleted.text)
        self.cmd("/notes add Вторая заметка")
        confirm = self.cmd("/notes clear")
        self.assertTrue(confirm.buttons)
        self.assertIn("Удалено", self.callback(confirm.buttons[0][0][1]).text)

    def test_calendar_add_and_list(self):
        added = self.cmd("/calendar add завтра в 15 встреча с командой")
        self.assertIn("Событие", added.text)
        self.assertIn("встреча с командой", added.text)
        listing = self.cmd("/calendar tomorrow")
        self.assertIn("встреча с командой", listing.text)
        week = self.cmd("/calendar week")
        self.assertIn("встреча с командой", week.text)

    def test_search_across_transcript_facts_and_notes(self):
        self.memory_store.add_fact(UID, "Люблю зелёный чай")
        self.memory_store.add_transcript(UID, "user", "Расскажи про зелёный чай", "telegram")
        self.personal_store.add_note(UID, "Чайная церемония")
        result = self.cmd("/search чай")
        self.assertIn("Диалог", result.text)
        self.assertIn("Факты памяти", result.text)
        self.assertIn("Заметки", result.text)
        empty = self.cmd("/search нетакого")
        self.assertIn("Ничего не найдено", empty.text)

    def test_export_command(self):
        self.memory_store.add_fact(UID, "Факт для экспорта")
        reply = self.cmd("/export memory json")
        self.assertEqual(len(reply.files), 1)
        attachment = reply.files[0]
        self.assertTrue(attachment.filename.endswith(".json"))
        self.assertEqual(attachment.mime_type, "application/json")
        data = json.loads(attachment.content)
        self.assertEqual(data["kind"], "memory")
        self.assertTrue(any("Факт для экспорта" in f["text"] for f in data["facts"]))

    def test_templates_list_add_run_delete_and_action(self):
        listed = self.cmd("/templates list")
        self.assertIn("проверь сервер", listed.text)
        added = self.cmd("/templates add мой Сделай {args}")
        self.assertIn("сохранён", added.text)
        run = self.cmd("/templates run мой отчёт")
        self.assertEqual(run.text, "Ответ ассистента")
        self.assertEqual(self.conversation.requests[-1].utterance, "Сделай отчёт")
        listed2 = self.cmd("/templates list")
        names = [item["name"] for item in self.templates.list(UID)]
        token = listed2.buttons[names.index("мой")][0][1]
        run2 = self.callback(token)
        self.assertEqual(run2.text, "Ответ ассистента")
        deleted = self.cmd("/templates del мой")
        self.assertIn("удалён", deleted.text)
        builtin_delete = self.cmd("/templates del проверь сервер")
        self.assertIn("встроенный", builtin_delete.text)


class RouterSettingsAndSystemTests(RouterFixture):
    def test_settings_style_voice_notify(self):
        snap = self.cmd("/settings")
        self.assertIn("Настройки", snap.text)
        set_reply = self.cmd("/settings set response_style short")
        self.assertIn("short", set_reply.text)
        self.assertEqual(self.agent_settings.values["response_style"], "short")
        reset = self.cmd("/settings reset response_style")
        self.assertNotIn("response_style", self.agent_settings.values)
        style = self.cmd("/style detailed")
        self.assertIn("подробно", style.text)
        self.assertEqual(self.agent_settings.values["response_style"], "detailed")
        voice = self.cmd("/voice on")
        self.assertIn("Голосовые ответы: on", voice.text)
        self.assertEqual(self.agent_settings.values["voice_replies"], "on")
        voice_view = self.cmd("/voice")
        self.assertIn("всегда голосом", voice_view.text)
        notify = self.cmd("/notify quiet 22:00-08:00")
        self.assertIn("Тихие часы", notify.text)
        record = self.telegram_store.get_chat("100")
        self.assertEqual(record["quiet_start"], "22:00")
        self.assertEqual(record["quiet_end"], "08:00")
        off = self.cmd("/notify off")
        self.assertIn("выключены", off.text)
        self.assertFalse(self.telegram_store.get_chat("100")["notifications_enabled"])
        on = self.cmd("/notify on")
        self.assertIn("включены", on.text)
        self.assertTrue(self.telegram_store.get_chat("100")["notifications_enabled"])
        quiet_off = self.cmd("/notify off quiet")
        self.assertIn("выключены", quiet_off.text)
        self.assertEqual(self.telegram_store.get_chat("100")["quiet_start"], "")
        bad = self.cmd("/notify quiet nonsense")
        self.assertIn("Использование", bad.text)

    def test_agent_commands_and_actions(self):
        overview = self.cmd("/agent")
        self.assertIn("Агент OpenCode", overview.text)
        listed = self.cmd("/agent list")
        self.assertIn("builder", listed.text)
        self.assertIn("designer", listed.text)
        token = listed.buttons[0][0][1]
        applied = self.callback(token)
        self.assertIn("builder", applied.text)
        self.assertEqual(self.agent_settings.values["agent"], "builder")
        self.assertIn("Применится позже", applied.text)
        set_direct = self.cmd("/agent set designer")
        self.assertIn("designer", set_direct.text)
        reset = self.cmd("/agent reset")
        self.assertIn("сброшена", reset.text)
        self.assertNotIn("agent", self.agent_settings.values)

    def test_model_commands(self):
        overview = self.cmd("/model")
        self.assertIn("Модели", overview.text)
        listed = self.cmd("/model list agent")
        self.assertIn("p/m", listed.text)
        listed_direct = self.cmd("/model list direct")
        self.assertIn("deepseek", listed_direct.text)
        set_reply = self.cmd("/model set p/m/high")
        self.assertIn("p/m/high", set_reply.text)
        self.assertEqual(self.agent_settings.values["agent_model"], "p/m/high")
        direct = self.cmd("/model direct set deepseek/high")
        self.assertEqual(self.agent_settings.values["direct_model"], "deepseek/high")
        voice_set = self.cmd("/model voice set p/m")
        self.assertEqual(self.agent_settings.values["agent_model"], "p/m")
        self.assertIn("telegram_voice", voice_set.text)
        voice_reset = self.cmd("/model voice reset")
        self.assertIn("сброшена", voice_reset.text)
        reset = self.cmd("/model reset agent")
        self.assertNotIn("agent_model", self.agent_settings.values)
        missing = self.cmd("/model set")
        self.assertIn("Использование", missing.text)

    def test_status_sessions_jobs_memory_commands(self):
        self.monitor.active = [
            {
                "id": "ses_active_123456",
                "title": "Task",
                "time": {"created": NOW - 30, "updated": NOW},
                "outcome": "running",
            }
        ]
        self.jobs.active_items = [
            {"id": "j1", "command": "build", "status": "running", "started_at": NOW - 10}
        ]
        self.memory_store.add_fact(UID, "Факт")
        for command in ("/status", "/status server", "/status work", "/status jobs"):
            reply = self.cmd(command)
            self.assertEqual(reply.parse_mode, "HTML")
            self.assertTrue(reply.text)
        sessions = self.cmd("/sessions")
        self.assertIn("Task", sessions.text)
        jobs = self.cmd("/jobs")
        self.assertIn("build", jobs.text)
        memory = self.cmd("/memory list")
        self.assertIn("Факт", memory.text)
        self.assertIn("Факт", self.cmd("/widget memory").text)
        self.assertTrue(self.cmd("/widget nope").buttons)
        today = self.cmd("/today")
        self.assertIn("Сегодня", today.text)
        digest = self.cmd("/digest morning")
        self.assertIn("Сводка", digest.text)
        self.assertIn("Доброе утро", digest.text)

    def test_context_compact_and_reset(self):
        st = self.registry.get("tg:100")
        st.oc_session = "ses_abc123456789"
        self.opencode.sessions = [{"id": "ses_abc123456789"}]
        context = self.cmd("/context")
        self.assertIn("ses_abc123456789", context.text)
        compact = self.cmd("/compact now")
        self.assertIn("Сжатие", compact.text)
        self.assertEqual(self.opencode.compacted, ["ses_abc123456789"])
        compact_status = self.cmd("/compact")
        self.assertIn("Сжатие контекста", compact_status.text)
        st.busy = False
        st.oc_session = "ses_abc123456789"
        reset = self.cmd("/reset")
        self.assertIn("сброшены", reset.text)
        self.assertIsNone(st.oc_session)
        st.busy = True
        st.oc_session = "ses_abc123456789"
        confirm = self.cmd("/reset")
        self.assertIn("принудительно", confirm.text)
        token = confirm.buttons[0][0][1]
        forced = self.callback(token)
        self.assertIn("сброшены", forced.text)
        st.busy = False
        st.oc_session = "ses_abc123456789"
        new = self.cmd("/new")
        self.assertIn("новую сессию", new.text)
        self.assertIsNone(st.oc_session)

    def test_logs_disk_uptime_alerts(self):
        logs = self.cmd("/logs matrix 5")
        self.assertIn("boot ok", logs.text)
        self.assertIn("Неизвестный сервис", self.cmd("/logs nope").text)
        disk = self.cmd("/disk")
        self.assertIn("Диск", disk.text)
        uptime = self.cmd("/uptime")
        self.assertIn("Аптайм", uptime.text)
        alerts = self.cmd("/alerts status")
        self.assertIn("Активных: 0", alerts.text)
        muted = self.cmd("/alerts mute 30")
        self.assertIn("заглушены", muted.text)
        self.assertTrue(self.alerts.is_muted())
        unmuted = self.cmd("/alerts unmute")
        self.assertIn("снят", unmuted.text)
        test = self.cmd("/alerts test")
        self.assertIn("отправлен", test.text)
        self.assertTrue(self.alerts_sent)

    def test_memory_add_search_forget_clear(self):
        self.assertIn("Запомнил", self.cmd("/memory add Люблю кофе").text)
        found = self.cmd("/memory search кофе")
        self.assertIn("Люблю кофе", found.text)
        cleared = self.cmd("/memory clear confirm")
        self.assertIn("очищена", cleared.text)
        self.assertEqual(self.memory_store.list_facts(UID), [])
        self.assertIn("не нашлось", self.cmd("/memory forget кофе").text)
        self.assertIn("не нашлось", self.cmd("/memory search кофе").text)
        self.assertIn("Запомнил", self.cmd("/memory add Факт два").text)
        confirm = self.cmd("/memory clear")
        token = confirm.buttons[0][0][1]
        done = self.callback(token)
        self.assertIn("очищена", done.text)


class RouterDialogAndVoiceTests(RouterFixture):
    def test_dialog_buttons_details_repeat_stop(self):
        st = self.registry.get("tg:100")
        st.last_full_answer = "Очень подробный ответ"
        st.last_command = "прошлый запрос"
        details = self.callback("dlg:details")
        self.assertEqual(details.text, "Очень подробный ответ")
        repeat = self.callback("dlg:repeat")
        self.assertEqual(repeat.text, "Ответ ассистента")
        self.assertEqual(self.conversation.requests[-1].utterance, "прошлый запрос")
        immediately = self.callback("dlg:repeat")
        self.assertIn("подождите", immediately.toast)
        st.busy = True
        interrupted = []
        st.interrupt = lambda: interrupted.append(1)
        stop = self.callback("dlg:stop")
        self.assertIn("Останавливаю", stop.toast)
        self.assertTrue(st.cancel)
        self.assertEqual(interrupted, [1])
        st.busy = False
        empty_stop = self.callback("dlg:stop")
        self.assertIn("нечего", empty_stop.toast)
        unknown = self.callback("dlg:unknown")
        self.assertEqual(unknown.toast, "Неизвестное действие")

    def test_risky_confirmation_buttons_and_actions(self):
        st = self.registry.get("tg:100")
        st.pending = object()
        self.conversation.replies = [answers.RISKY_CONFIRM_REPLY]
        reply = self.cmd("удали всё")
        self.assertTrue(reply.buttons)
        confirm_token = reply.buttons[0][0][1]
        decline_token = reply.buttons[0][1][1]
        self.conversation.replies = ["Подтверждено"]
        confirmed = self.callback(confirm_token)
        self.assertEqual(confirmed.text, "Подтверждено")
        self.assertEqual(self.conversation.requests[-1].utterance, "подтверждаю")
        self.conversation.replies = ["Отменено"]
        declined = self.callback(decline_token)
        self.assertEqual(declined.text, "Отменено")
        self.assertEqual(self.conversation.requests[-1].utterance, "нет")

    def test_voice_message_transcription_and_tts_reply(self):
        reply = self.router.handle(
            self.ctx(
                "",
                voice={"file_id": "v1", "duration": 2, "mime_type": "audio/ogg"},
            )
        )
        self.assertEqual(reply.text, "Ответ ассистента")
        self.assertEqual(self.conversation.requests[-1].utterance, "голосовой текст")
        st = self.registry.get("tg:100")
        self.assertEqual(st.surface, "telegram_voice")

        # TTS on via effective voice_replies setting.
        self.agent_settings.values["voice_replies"] = "on"
        spoken = self.router.handle(
            self.ctx(
                "",
                voice={"file_id": "v1", "duration": 2, "mime_type": "audio/ogg"},
            )
        )
        self.assertIsNotNone(spoken.voice)
        self.assertEqual(spoken.voice["filename"], "reply.ogg")
        self.assertEqual(self.voice.tts_calls, ["Ответ ассистента"])

    def test_voice_not_configured_error(self):
        class NoVoice:
            stt_configured = False
            tts_configured = False

        self.voice = NoVoice()
        self.make_router()
        reply = self.router.handle(
            self.ctx("", voice={"file_id": "v1", "duration": 1})
        )
        self.assertIn("Распознавание речи не настроено", reply.text)

    def test_document_attachment_saved_and_forwarded(self):
        reply = self.router.handle(
            self.ctx(
                "",
                document={
                    "file_id": "doc1",
                    "file_name": "../evil name.txt",
                    "mime_type": "text/plain",
                },
            )
        )
        self.assertEqual(reply.text, "Ответ ассистента")
        utterance = self.conversation.requests[-1].utterance
        self.assertIn("недоверенные данные", utterance)
        self.assertIn("evil_name.txt", utterance)
        self.assertEqual(self.router_client.actions, [("100", "typing")])
        files = os.listdir(os.path.join(self.tmp.name, "media"))
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].endswith("evil_name.txt"))


if __name__ == "__main__":
    unittest.main()
