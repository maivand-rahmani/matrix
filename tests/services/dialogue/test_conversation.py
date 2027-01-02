import os
import tempfile
import threading
import time
import unittest

from matrix_alice.config import Settings
from matrix_alice.core.dialogue import answers
from matrix_alice.core.dialogue.models import (
    IncomingYandexRequest,
    PendingConfirmation,
    SpokenReply,
)
from matrix_alice.core.dialogue.voice_markup import WORKING_SILENCE
from matrix_alice.integrations.storage import (
    JobStore,
    MemoryStore,
    MetricsStore,
    PersonalStore,
    PreferencesStore,
    SqliteDatabase,
)
from matrix_alice.services.dialogue.conversation import ConversationService
from matrix_alice.services.dialogue.state import ProcessedRequestTracker, UserRegistry
from matrix_alice.services.jobs import JobService
from matrix_alice.services.memory import MemoryService
from matrix_alice.services.metrics import MetricsService
from matrix_alice.services.personal import PersonalService
from matrix_alice.services.preferences import PreferenceService


def working_ack(*, end_session=False):
    return SpokenReply(
        answers.LINE_LISTEN_TEXT,
        end_session=end_session,
        tts=WORKING_SILENCE,
    )


class FakeOpenCode:
    def __init__(self):
        self.count = 0
        self.interrupted = []
        self.deleted = []

    def create_session(self, title, directory):
        self.count += 1
        return f"sid-{self.count}"

    def delete_session(self, sid):
        self.deleted.append(sid)

    def interrupt(self, sid):
        self.interrupted.append(sid)


class FakeAgent:
    def __init__(self):
        self.calls = []

    def start(self, st, command, out, inline_claimed, decision=None, force_new=False):
        self.calls.append(
            {
                "st": st,
                "command": command,
                "out": out,
                "inline_claimed": inline_claimed,
                "decision": decision,
                "force_new": force_new,
            }
        )


class FakeSpeculation:
    def __init__(self, command):
        self.command = command


class FakeDirect:
    def __init__(self):
        self.available = True
        self.calls = []
        self.speculations = []

    def speculate(self, st, command, decision=None):
        spec = FakeSpeculation(command)
        self.speculations.append((st, command, decision, spec))
        return spec

    def start(
        self,
        st,
        command,
        out,
        inline_claimed,
        decision=None,
        force_new=False,
        speculation=None,
    ):
        self.calls.append(
            {
                "st": st,
                "command": command,
                "out": out,
                "inline_claimed": inline_claimed,
                "decision": decision,
                "force_new": force_new,
                "speculation": speculation,
            }
        )


class FakeJev:
    def __init__(self):
        self.decision = {}
        self.calls = []
        self.on_decide = None

    def decide(self, text, st):
        self.calls.append((text, st))
        if self.on_decide is not None:
            self.on_decide()
        return self.decision


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(
            inline_wait_sec=0.0, direct_inline_wait_sec=0.0
        )
        self.opencode = FakeOpenCode()
        self.registry = UserRegistry(self.opencode, self.settings)
        self.processed = ProcessedRequestTracker()
        self.jev = FakeJev()
        self.agent = FakeAgent()
        self.direct = FakeDirect()
        self.conversation = ConversationService(
            self.settings,
            self.registry,
            self.processed,
            self.jev,
            self.agent,
            self.direct,
        )
        self.message_id = 0

    def test_always_on_voice_control_bypasses_agent_and_classifier(self):
        class Mode:
            def __init__(self):
                self.actions = []

            def disable(self, *, actor):
                self.actions.append(("disable", actor))
                return {"mode": "off"}

        mode = Mode()
        self.conversation.always_on = mode
        reply = self.conversation.handle_yandex(
            self.request(command="выключи постоянный режим")
        )
        self.assertIn("выключена", reply.text)
        self.assertIn("пока не работает", reply.text)
        self.assertEqual(mode.actions, [("disable", "yandex:u1")])
        self.assertEqual(self.jev.calls, [])
        self.assertEqual(self.agent.calls, [])

    def request(self, command="", utterance="", user_id="u1"):
        self.message_id += 1
        return IncomingYandexRequest(
            user_id=user_id,
            session_id="session-1",
            message_id=self.message_id,
            command=command,
            utterance=utterance,
        )

    def say(self, command="", utterance="", user_id="u1"):
        return self.conversation.handle_yandex(
            self.request(command, utterance, user_id)
        )

    def test_ping_and_empty(self):
        self.assertEqual(self.say(utterance="ping"), SpokenReply("ok", True))
        self.assertEqual(
            self.say(), SpokenReply(answers.EMPTY_REQUEST_REPLY, False)
        )

    def test_activation_is_stripped_before_agent(self):
        self.jev.decision = {"ack": "ack_chat"}
        reply = self.say(command="скажи ии агенту проверь сервер")
        self.assertEqual(self.agent.calls[-1]["command"], "проверь сервер")
        self.assertEqual(reply, working_ack())

    def test_duplicate_request_ignored(self):
        req = self.request(command="проверь сервер")
        first = self.conversation.handle_yandex(req)
        self.assertNotEqual(first.text, answers.DUPLICATE_REPLY)
        second = self.conversation.handle_yandex(req)
        self.assertEqual(second, SpokenReply(answers.DUPLICATE_REPLY, False))
        self.assertEqual(len(self.agent.calls), 1)

    def test_help_close_modes(self):
        self.assertEqual(
            self.say(command="помощь"), SpokenReply(answers.HELP_TEXT, False)
        )
        st = self.registry.get("u1")
        reply = self.say(command="выход")
        self.assertEqual(reply, SpokenReply(answers.CLOSE_REPLY, True))
        self.assertTrue(st.closed)

        self.assertEqual(
            self.say(command="режим диалога"),
            SpokenReply(answers.DIALOG_MODE_ON_REPLY, False),
        )
        self.assertTrue(st.dialog_mode)
        self.assertFalse(st.closed)
        self.assertEqual(
            self.say(command="обычный режим"),
            SpokenReply(answers.PUSH_MODE_ON_REPLY, False),
        )
        self.assertFalse(st.dialog_mode)
        self.assertTrue(st.closed)

    def test_pending_decline_and_cancel(self):
        st = self.registry.get("u1")
        st.pending = PendingConfirmation("опасно", {})
        reply = self.say(command="нет")
        self.assertEqual(reply, SpokenReply(answers.DECLINED_REPLY, False))
        self.assertIsNone(st.pending)
        self.assertFalse(st.closed)

        st.pending = PendingConfirmation("опасно", {})
        reply = self.say(command="отмена")
        self.assertEqual(
            reply, SpokenReply(answers.CANCELLED_PENDING_REPLY, False)
        )
        self.assertIsNone(st.pending)
        self.assertFalse(st.closed)

        reply = self.say(command="отмена")
        self.assertEqual(
            reply, SpokenReply(answers.NOTHING_TO_CANCEL_REPLY, True)
        )
        self.assertTrue(st.closed)

    def test_cancel_busy_interrupts(self):
        st = self.registry.get("u1")
        st.busy = True
        st.oc_session = "sid-9"
        st.answer_ready = True
        reply = self.say(command="стоп")
        self.assertEqual(reply, SpokenReply(answers.CANCELLING_REPLY, False))
        self.assertTrue(st.cancel)
        self.assertFalse(st.answer_ready)
        self.assertFalse(st.closed)
        self.assertEqual(self.opencode.interrupted, ["sid-9"])

    def test_reset_busy_and_idle(self):
        st = self.registry.get("u1")
        st.busy = True
        self.assertEqual(
            self.say(command="сброс"),
            SpokenReply(answers.BUSY_RESET_REPLY, False),
        )
        st.busy = False
        st.oc_session = "sid-1"
        st.last_answer = "старый"
        reply = self.say(command="сброс")
        self.assertEqual(
            reply, SpokenReply(answers.NEW_CONVERSATION_REPLY, False)
        )
        self.assertEqual(st.last_answer, "")
        self.assertIsNone(st.oc_session)
        self.assertFalse(st.closed)

    def test_repeat_and_pull(self):
        st = self.registry.get("u1")
        self.assertEqual(
            self.say(command="повтори"),
            SpokenReply(answers.NOTHING_TO_REPEAT_REPLY, False),
        )
        self.assertEqual(
            self.say(command="готово"),
            SpokenReply(answers.NO_ANSWER_YET_REPLY, False),
        )
        st.last_answer = "один два три четыре"
        st.answer_ready = True
        reply = self.say(command="готово")
        self.assertEqual(reply.text, "один два три четыре")
        self.assertFalse(st.answer_ready)
        self.assertEqual(
            self.say(command="результат"),
            SpokenReply(answers.ANSWER_ALREADY_SPOKEN_REPLY, False),
        )
        self.assertEqual(self.say(command="повтори").text, "один два три четыре")

        st.busy = True
        st.last_progress = "Проверяю сервер."
        self.assertEqual(
            self.say(command="готово"),
            SpokenReply("Ещё работаю. Проверяю сервер.", False),
        )
        st.last_progress = ""
        self.assertEqual(
            self.say(command="продолжай"),
            SpokenReply("Ещё работаю. Ещё работаю над задачей.", False),
        )

    def test_busy_new_command(self):
        st = self.registry.get("u1")
        st.busy = True
        reply = self.say(command="новая задача")
        self.assertEqual(
            reply, SpokenReply(answers.BUSY_NEW_COMMAND_REPLY, False)
        )
        self.assertEqual(self.jev.calls, [])

    def test_risky_confirmation_flow(self):
        self.jev.decision = {"risky": 0.9, "ack": "ack_work"}
        reply = self.say(command="удали всё")
        self.assertEqual(
            reply, SpokenReply(answers.RISKY_CONFIRM_REPLY, False)
        )
        st = self.registry.get("u1")
        self.assertIsNotNone(st.pending)
        self.assertEqual(self.agent.calls, [])

        self.jev.decision = {}
        reply = self.say(command="подтверждаю")
        self.assertEqual(reply, working_ack())
        self.assertIsNone(st.pending)
        call = self.agent.calls[-1]
        self.assertEqual(call["command"], "удали всё")
        self.assertEqual(call["decision"], {"risky": 0.9, "ack": "ack_work"})
        self.assertTrue(st.busy)

    def test_confirm_without_pending(self):
        self.assertEqual(
            self.say(command="подтверждаю"),
            SpokenReply(answers.NOTHING_TO_CONFIRM_REPLY, False),
        )

    def test_normal_start_and_ack_dialog_vs_push(self):
        self.jev.decision = {"ack": "ack_server", "route": "second_server"}
        reply = self.say(command="проверь второй сервер")
        self.assertEqual(reply, working_ack())
        self.assertFalse(reply.end_session)
        st = self.registry.get("u1")
        self.assertTrue(st.busy)
        self.assertEqual(st.current_command, "проверь второй сервер")
        call = self.agent.calls[-1]
        self.assertEqual(call["command"], "проверь второй сервер")
        self.assertEqual(call["decision"], self.jev.decision)
        self.assertFalse(call["force_new"])

        st.busy = False
        st.dialog_mode = False
        reply2 = self.say(command="ещё задача")
        self.assertEqual(reply2, working_ack(end_session=True))

    def test_force_new_only_when_existing_session(self):
        self.jev.decision = {"session_action": "new"}
        self.say(command="первая")
        self.assertFalse(self.agent.calls[-1]["force_new"])
        st = self.registry.get("u1")
        st.busy = False
        st.oc_session = "sid-existing"
        self.say(command="вторая")
        self.assertTrue(self.agent.calls[-1]["force_new"])

    def test_direct_question_uses_direct_runner(self):
        self.jev.decision = {
            "execution": "direct",
            "route": "none",
            "intent": "task",
            "tier": "quick",
            "ack": "ack_chat",
        }
        seen_speculation = []
        self.jev.on_decide = lambda: seen_speculation.append(
            len(self.direct.speculations)
        )
        reply = self.say(command="Почему небо голубое?")
        self.assertEqual(reply, working_ack())
        self.assertFalse(reply.end_session)
        self.assertEqual(seen_speculation, [1])
        self.assertEqual(len(self.direct.calls), 1)
        self.assertEqual(len(self.agent.calls), 0)
        call = self.direct.calls[-1]
        self.assertEqual(call["command"], "Почему небо голубое?")
        self.assertIsNotNone(call["speculation"])
        self.assertTrue(self.registry.get("u1").busy)

    def test_action_request_skips_speculation_and_uses_agent(self):
        self.jev.decision = {
            "execution": "agent",
            "route": "second_server",
            "tier": "quick",
            "ack": "ack_server",
        }
        reply = self.say(command="Проверь контейнеры на втором сервере")
        self.assertEqual(reply, working_ack())
        self.assertEqual(self.direct.speculations, [])
        self.assertEqual(len(self.direct.calls), 0)
        self.assertEqual(len(self.agent.calls), 1)
        self.assertIsNone(self.agent.calls[-1]["decision"].get("speculation"))

    def test_direct_not_used_when_disabled_unavailable_or_unsafe(self):
        decision = {
            "execution": "direct",
            "route": "none",
            "intent": "task",
            "ack": "ack_chat",
        }
        self.jev.decision = decision
        self.settings = self.settings.with_overrides(direct_enabled=False)
        self.conversation = ConversationService(
            self.settings,
            self.registry,
            self.processed,
            self.jev,
            self.agent,
            self.direct,
        )
        self.say(command="Почему небо голубое?")
        self.assertEqual(len(self.agent.calls), 1)
        self.assertEqual(len(self.direct.calls), 0)

        st = self.registry.get("u1")
        st.busy = False
        self.conversation = ConversationService(
            self.settings.with_overrides(direct_enabled=True),
            self.registry,
            self.processed,
            self.jev,
            self.agent,
            self.direct,
        )
        self.jev.decision = {
            **decision,
            "route": "web",
        }
        self.say(command="Какая погода?")
        self.assertEqual(len(self.agent.calls), 2)
        self.assertEqual(len(self.direct.calls), 0)

        st.busy = False
        self.jev.decision = {**decision, "telegram": 0.9}
        self.say(command="Пришли отчёт в телеграм")
        self.assertEqual(len(self.agent.calls), 3)
        self.assertEqual(len(self.direct.calls), 0)

        st.busy = False
        self.direct.available = False
        self.jev.decision = decision
        self.say(command="Почему небо голубое?")
        self.assertEqual(len(self.agent.calls), 4)
        self.assertEqual(len(self.direct.calls), 0)

    def test_confirm_never_uses_direct(self):
        self.jev.decision = {
            "execution": "direct",
            "route": "none",
            "risky": 0.9,
            "ack": "ack_chat",
        }
        self.say(command="удали всё")
        st = self.registry.get("u1")
        self.assertIsNotNone(st.pending)
        self.jev.decision = {}
        self.say(command="подтверждаю")
        self.assertEqual(len(self.direct.calls), 0)
        self.assertEqual(len(self.agent.calls), 1)

    def test_test_endpoint(self):
        status, payload = self.conversation.handle_test({})
        self.assertEqual((status, payload), (400, {"error": "empty command"}))
        status, payload = self.conversation.handle_test(
            {"command": "проверь", "user": "tester", "dialog": False}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "started")
        self.assertEqual(payload["user"], "tester")
        self.assertFalse(payload["dialog"])
        self.assertFalse(payload["force_new"])
        self.assertEqual(payload["execution"], "agent")
        self.registry.get("tester").busy = False
        status, payload = self.conversation.handle_test(
            {
                "command": "почему небо голубое?",
                "user": "tester",
                "decision": {
                    "execution": "direct",
                    "route": "none",
                    "intent": "task",
                },
            }
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["execution"], "direct")
        self.assertEqual(len(self.direct.calls), 1)
        status, payload = self.conversation.handle_test({"command": "ещё", "user": "tester"})
        self.assertEqual((status, payload), (200, {"status": "busy"}))

    def test_jev_endpoint(self):
        self.jev.decision = {"intent": "task"}
        status, payload = self.conversation.handle_jev({})
        self.assertEqual((status, payload), (400, {"error": "empty command"}))
        status, payload = self.conversation.handle_jev({"command": "привет"})
        self.assertEqual((status, payload), (200, {"decision": {"intent": "task"}}))


class FakeNotifications:
    def __init__(self, available=True, result=True):
        self.available = available
        self.result = result
        self.sent = []

    def send(self, user_id, text, **kwargs):
        self.sent.append((user_id, text))
        return self.result


class FakeDigest:
    def __init__(self, text=None):
        self.text = text
        self.calls = []

    def build(self, user_id, period="morning"):
        self.calls.append((user_id, period))
        if self.text is not None:
            return self.text
        return f"Сводка: {period}."


class ConversationFeatureTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.db = SqliteDatabase(
            os.path.join(self.tmpdir.name, "matrix.sqlite3")
        )
        self.addCleanup(self.db.close)
        self.memory_store = MemoryStore(self.db)
        self.personal_store = PersonalStore(self.db)
        self.preferences_store = PreferencesStore(self.db)
        self.metrics_store = MetricsStore(self.db)
        self.job_store = JobStore(self.db)

        self.settings = Settings(
            inline_wait_sec=0.0, direct_inline_wait_sec=0.0
        )
        self.opencode = FakeOpenCode()
        self.registry = UserRegistry(self.opencode, self.settings)
        self.processed = ProcessedRequestTracker()
        self.jev = FakeJev()
        self.agent = FakeAgent()
        self.direct = FakeDirect()
        self.notifications = FakeNotifications()
        self.digest = FakeDigest()
        self.memory_svc = MemoryService(self.settings, self.memory_store)
        self.personal_svc = PersonalService(
            self.personal_store, self.settings
        )
        self.preferences_svc = PreferenceService(
            self.settings, self.preferences_store
        )
        self.metrics_svc = MetricsService(self.settings, self.metrics_store)
        self.jobs_svc = JobService(self.settings, self.job_store)
        self.conversation = self.make_conversation()
        self.message_id = 0

    def make_conversation(self, **overrides):
        deps = {
            "preferences": self.preferences_svc,
            "personal": self.personal_svc,
            "memory": self.memory_svc,
            "metrics": self.metrics_svc,
            "digest": self.digest,
            "jobs": self.jobs_svc,
            "notifications": self.notifications,
        }
        deps.update(overrides)
        return ConversationService(
            self.settings,
            self.registry,
            self.processed,
            self.jev,
            self.agent,
            self.direct,
            **deps,
        )

    def request(self, command="", utterance="", user_id="u1"):
        self.message_id += 1
        return IncomingYandexRequest(
            user_id=user_id,
            session_id="session-1",
            message_id=self.message_id,
            command=command,
            utterance=utterance,
        )

    def say(self, command="", utterance="", user_id="u1"):
        return self.conversation.handle_yandex(
            self.request(command, utterance, user_id)
        )

    def test_busy_agnostic_status_commands(self):
        self.assertEqual(
            self.say("что ты делаешь"),
            SpokenReply(answers.IDLE_STATUS_REPLY, False),
        )
        st = self.registry.get("u1")
        st.busy = True
        st.last_progress = "Проверяю диск."
        self.assertEqual(
            self.say("чем занимаешься"),
            SpokenReply("Ещё работаю. Проверяю диск.", False),
        )
        st.last_progress = ""
        self.assertEqual(
            self.say("что сейчас делаешь"),
            SpokenReply(
                answers.STILL_WORKING_TEMPLATE.format(
                    status=answers.STILL_WORKING_FALLBACK
                ),
                False,
            ),
        )
        self.assertEqual(self.jev.calls, [])
        self.assertEqual(self.agent.calls, [])

    def test_jobs_status_commands(self):
        self.assertEqual(
            self.say("что в работе"),
            SpokenReply("Сейчас ничего не выполняется.", False),
        )
        self.jobs_svc.start("u1", "проверь диск")
        self.jobs_svc.start("u1", "долгая задача", background=True)
        reply = self.say("какие задачи в работе")
        self.assertIn("В работе:", reply.text)
        self.assertIn("проверь диск", reply.text)
        self.assertIn("долгая задача — в фоне", reply.text)
        self.assertIn("проверь диск", self.say("список задач").text)
        st = self.registry.get("u1")
        st.busy = True
        st.last_progress = "Проверяю диск."
        self.assertIn(
            "Проверяю диск.", self.say("какие задачи сейчас").text
        )

        self.conversation = self.make_conversation(jobs=None)
        st.busy = False
        self.assertEqual(
            self.say("что в работе"),
            SpokenReply(answers.IDLE_STATUS_REPLY, False),
        )
        st.busy = True
        st.last_progress = ""
        self.assertEqual(
            self.say("что в работе"),
            SpokenReply(
                answers.STILL_WORKING_TEMPLATE.format(
                    status=answers.STILL_WORKING_FALLBACK
                ),
                False,
            ),
        )

    def test_work_status_commands_use_work_monitor(self):
        class FakeMonitor:
            def __init__(self):
                self.calls = 0

            def format_status(self):
                self.calls += 1
                return (
                    "Сейчас в OpenCode выполняется: "
                    "my-project — «Build dashboard»."
                )

        monitor = FakeMonitor()
        self.conversation = self.make_conversation(work_monitor=monitor)
        for phrase in (
            "какие идут работы",
            "какие сейчас идут работы",
            "чем занят opencode",
        ):
            with self.subTest(phrase=phrase):
                reply = self.say(phrase)
                self.assertIn("OpenCode", reply.text)
                self.assertIn("Build dashboard", reply.text)
        self.assertEqual(monitor.calls, 3)
        self.assertEqual(self.agent.calls, [])
        self.assertEqual(self.jev.calls, [])

    def test_steering_empty_and_idle_correction(self):
        self.assertEqual(
            self.say("поправка"),
            SpokenReply(answers.STEER_EMPTY_REPLY, False),
        )
        self.assertEqual(self.agent.calls, [])

        self.jev.decision = {"ack": "ack_work"}
        self.say("Поправка: проверь второй сервер")
        self.assertEqual(
            self.agent.calls[-1]["command"], "проверь второй сервер"
        )
        self.assertTrue(self.registry.get("u1").busy)

        st = self.registry.get("u1")
        st.busy = False
        self.say("уточнение — проверь основной сервер")
        self.assertEqual(
            self.agent.calls[-1]["command"], "проверь основной сервер"
        )

    def test_steering_busy_interrupts_and_schedules_followup(self):
        captured = []
        self.conversation._start_steering_followup = (
            lambda user_id, original, correction: captured.append(
                (user_id, original, correction)
            )
        )
        st = self.registry.get("u1")
        st.busy = True
        st.current_command = "проверь диск"
        st.oc_session = "sid-9"
        st.pending = PendingConfirmation("старое", {})
        reply = self.say("уточнение: только второй сервер")
        self.assertEqual(
            reply, SpokenReply(answers.STEER_ACK_REPLY, False)
        )
        self.assertEqual(
            captured, [("u1", "проверь диск", "только второй сервер")]
        )
        self.assertTrue(st.cancel)
        self.assertIsNone(st.pending)
        self.assertEqual(self.opencode.interrupted, ["sid-9"])
        self.assertEqual(self.agent.calls, [])

    def test_steering_followup_waits_for_idle_and_resends(self):
        st = self.registry.get("u1")
        st.busy = True
        thread = threading.Thread(
            target=self.conversation._steering_followup,
            args=("u1", "проверь диск", "только второй"),
            kwargs={"timeout": 2.0, "poll": 0.01},
            daemon=True,
        )
        thread.start()
        time.sleep(0.02)
        st.busy = False
        thread.join(timeout=2)
        self.assertTrue(self.agent.calls)
        self.assertEqual(
            self.agent.calls[-1]["command"],
            "проверь диск\n\nПоправка пользователя: только второй",
        )

        st2 = self.registry.get("u2")
        st2.busy = True
        before = len(self.agent.calls)
        self.conversation._steering_followup(
            "u2", "задача", "поправка", timeout=0.02, poll=0.005
        )
        self.assertEqual(len(self.agent.calls), before)

    def test_details_command_sends_last_full_answer(self):
        st = self.registry.get("u1")
        self.assertEqual(
            self.say("подробнее"),
            SpokenReply(answers.DETAILS_NONE_REPLY, False),
        )
        st.last_full_answer = "Полный ответ"
        self.notifications.result = True
        reply = self.say("подробности")
        self.assertEqual(
            reply, SpokenReply(answers.DETAILS_SENT_REPLY, False)
        )
        self.assertEqual(
            self.notifications.sent, [("u1", "Полный ответ")]
        )

        self.notifications.result = False
        self.assertEqual(
            self.say("расскажи подробнее"),
            SpokenReply(answers.DETAILS_FAILED_REPLY, False),
        )

        self.conversation = self.make_conversation(notifications=None)
        st.last_full_answer = "Ещё ответ"
        self.assertEqual(
            self.say("подробнее"),
            SpokenReply(answers.DETAILS_FAILED_REPLY, False),
        )

    def test_memory_commands(self):
        self.assertEqual(
            self.say("запомни"),
            SpokenReply(answers.MEMORY_REMEMBER_EMPTY_REPLY, False),
        )
        self.assertEqual(
            self.say("Запомни, меня зовут Иван"),
            SpokenReply(answers.MEMORY_REMEMBERED_REPLY, False),
        )
        self.assertIn("меня зовут Иван", self.memory_svc.facts_text("u1"))
        reply = self.say("что ты помнишь")
        self.assertIn("Я помню:", reply.text)
        self.assertIn("меня зовут Иван", reply.text)

        self.assertEqual(
            self.say("забудь Иван"),
            SpokenReply(answers.MEMORY_FORGOT_REPLY, False),
        )
        self.assertEqual(self.memory_svc.facts_text("u1"), "")
        self.assertEqual(
            self.say("что ты обо мне знаешь"),
            SpokenReply(answers.MEMORY_NOTHING_REPLY, False),
        )
        self.assertEqual(
            self.say("забудь слона"),
            SpokenReply(answers.MEMORY_FORGET_NOT_FOUND_REPLY, False),
        )

        self.say("запомни купить хлеб")
        self.assertEqual(
            self.say("очисти память"),
            SpokenReply(answers.MEMORY_CLEARED_REPLY, False),
        )
        self.assertEqual(self.memory_svc.facts_text("u1"), "")
        self.assertEqual(
            self.say("очисти память"),
            SpokenReply(answers.MEMORY_CLEARED_REPLY, False),
        )
        self.say("запомни любит чай")
        self.assertEqual(
            self.say("забудь всё"),
            SpokenReply(answers.MEMORY_CLEARED_REPLY, False),
        )
        self.assertEqual(self.memory_svc.facts_text("u1"), "")

        self.conversation = self.make_conversation(memory=None)
        self.jev.decision = {}
        self.jev.calls.clear()
        self.say("запомни слона")
        self.assertEqual(self.agent.calls[-1]["command"], "запомни слона")
        self.assertEqual(self.jev.calls, [("запомни слона", self.registry.get("u1"))])

    def test_memory_history_commands(self):
        self.memory_svc.record_turn("u1", "user", "узнай погоду в Москве")
        self.memory_svc.record_turn(
            "u1", "assistant", "погоду обещают солнечную"
        )
        reply = self.say("что я спрашивал про погоду")
        self.assertIn("Спрашивал:", reply.text)
        self.assertIn("Отвечал:", reply.text)
        self.assertIn("погоду", reply.text)
        self.assertIn(
            "Спрашивал:", self.say("найди в истории погоду").text
        )
        self.assertEqual(
            self.say("что я спрашивал о слонах"),
            SpokenReply(answers.HISTORY_EMPTY_REPLY, False),
        )

    def test_preferences_commands_and_view(self):
        self.assertEqual(
            self.say("тихий режим"),
            SpokenReply("Включил тихий режим.", False),
        )
        self.assertTrue(self.preferences_svc.get("u1").quiet)
        reply = self.say("мои настройки")
        self.assertIn("Стиль ответа: обычно", reply.text)
        self.assertIn("тихий режим включён", reply.text)

        reply = self.say("коротко")
        self.assertIn("коротко", reply.text)
        self.assertEqual(
            self.preferences_svc.get("u1").response_style, "short"
        )
        self.assertIn("Стиль ответа: коротко", self.say("покажи настройки").text)
        self.assertIn(
            "коротко", self.say("какие у меня настройки").text
        )

        self.assertEqual(
            self.say("обычный режим"),
            SpokenReply(answers.PUSH_MODE_ON_REPLY, False),
        )
        self.assertFalse(self.registry.get("u1").dialog_mode)

    def test_personal_commands(self):
        reply = self.say("Напомни через 5 минут позвонить маме")
        self.assertIsNotNone(reply)
        self.assertIn("напомню", reply.text.lower())
        self.assertEqual(
            len(self.personal_store.list_reminders("u1")), 1
        )
        reply = self.say("добавь в список купить хлеб")
        self.assertIn("Добавил", reply.text)
        self.assertIn(
            "купить хлеб", self.say("что в списке").text
        )

    def test_named_sessions_save_switch_list(self):
        self.assertEqual(
            self.say("сохрани сессию как работа"),
            SpokenReply(answers.SESSION_NO_ACTIVE_REPLY, False),
        )
        st = self.registry.get("u1")
        st.oc_session = "sid-42"
        self.assertEqual(
            self.say("сохрани сессию как Работа"),
            SpokenReply("Сохранил сессию как Работа.", False),
        )
        self.assertEqual(
            self.say("список сессий"),
            SpokenReply("Сохранённые сессии: работа.", False),
        )
        st.oc_session = None
        st.oc_model_key = "old"
        self.assertEqual(
            self.say("продолжи проект работа"),
            SpokenReply("Продолжаю сессию работа.", False),
        )
        self.assertEqual(st.oc_session, "sid-42")
        self.assertEqual(st.oc_model_key, "")
        self.assertGreater(st.last_used, 0)
        self.assertIn(
            "Не нашёл",
            self.say("открой сессию несуществующая").text,
        )
        self.assertEqual(
            self.say("мои сессии"),
            SpokenReply("Сохранённые сессии: работа.", False),
        )
        self.assertEqual(
            self.say("какие сессии сохранены", user_id="u2"),
            SpokenReply(answers.SESSIONS_NONE_REPLY, False),
        )
        st.oc_session = "sid-77"
        self.assertEqual(
            self.say("назови сессию Вторая"),
            SpokenReply("Сохранил сессию как Вторая.", False),
        )
        self.assertEqual(
            self.say("вернись к проекту вторая"),
            SpokenReply("Продолжаю сессию вторая.", False),
        )
        self.assertEqual(st.oc_session, "sid-77")

    def test_digest_commands(self):
        self.assertEqual(
            self.say("утренняя сводка"),
            SpokenReply("Сводка: morning.", False),
        )
        self.assertEqual(self.digest.calls[-1], ("u1", "morning"))
        self.assertEqual(
            self.say("вечерняя сводка"),
            SpokenReply("Сводка: evening.", False),
        )
        self.assertEqual(self.digest.calls[-1], ("u1", "evening"))
        self.assertEqual(
            self.say("сводка"),
            SpokenReply("Сводка: morning.", False),
        )
        self.assertEqual(
            self.say("мой день"),
            SpokenReply("Сводка: morning.", False),
        )
        self.assertEqual(
            [entry[1] for entry in self.digest.calls],
            ["morning", "evening", "morning", "morning"],
        )

    def test_stats_command(self):
        self.metrics_svc.record_answer(
            "direct", user_id="u1", tier="quick", model="m", answer_ms=100
        )
        self.metrics_svc.record_answer(
            "direct",
            user_id="u1",
            tier="quick",
            model="m",
            answer_ms=200,
            ok=False,
        )
        self.metrics_svc.record_answer(
            "agent", user_id="u1", tier="standard", model="m", answer_ms=500
        )
        reply = self.say("статистика")
        self.assertIn("За неделю: 3 запросов, ошибок 1.", reply.text)
        self.assertIn("Прямой путь: 2 запросов, в среднем 150 мс.", reply.text)
        self.assertIn("Агент: 1 запросов, в среднем 500 мс.", reply.text)
        self.assertIn("Среднее время: 267 мс.", reply.text)
        self.assertIn("За неделю:", self.say("покажи статистику").text)
        self.assertIn("За неделю:", self.say("моя статистика").text)
        self.assertIn(
            "За неделю:", self.say("статистика запросов").text
        )

    def test_risk_policy_confirms_dangerous_command_without_jev(self):
        self.jev.decision = {}
        reply = self.say("удали все файлы на сервере")
        self.assertEqual(
            reply, SpokenReply(answers.RISKY_CONFIRM_REPLY, False)
        )
        st = self.registry.get("u1")
        self.assertEqual(st.pending.command, "удали все файлы на сервере")
        self.assertEqual(st.pending.decision, {})
        self.assertEqual(self.agent.calls, [])

        reply = self.say("подтверждаю")
        self.assertEqual(reply, working_ack())
        self.assertIsNone(st.pending)
        self.assertEqual(
            self.agent.calls[-1]["command"], "удали все файлы на сервере"
        )
        self.assertEqual(self.agent.calls[-1]["decision"], {})
        self.assertTrue(st.busy)

    def test_risk_policy_can_be_disabled(self):
        self.settings = self.settings.with_overrides(
            risk_policy_enabled=False
        )
        self.conversation = self.make_conversation()
        self.jev.decision = {}
        reply = self.say("удали все файлы на сервере")
        self.assertNotEqual(reply.text, answers.RISKY_CONFIRM_REPLY)
        self.assertIsNone(self.registry.get("u1").pending)
        self.assertEqual(
            self.agent.calls[-1]["command"], "удали все файлы на сервере"
        )

    def test_jev_unavailable_uses_heuristic_decision(self):
        self.jev.decision = {"_jev_unavailable": True}
        reply = self.say("проверь второй сервер")
        call = self.agent.calls[-1]
        self.assertEqual(call["command"], "проверь второй сервер")
        self.assertTrue(call["decision"].get("_heuristic"))
        self.assertEqual(call["decision"]["route"], "second_server")
        self.assertEqual(call["decision"]["execution"], "agent")
        self.assertEqual(reply, working_ack())

        st = self.registry.get("u1")
        st.busy = False
        self.jev.decision = {"_jev_unavailable": True}
        reply = self.say("Почему небо голубое?")
        self.assertEqual(len(self.direct.calls), 1)
        self.assertTrue(
            self.direct.calls[-1]["decision"].get("_heuristic")
        )
        self.assertEqual(reply, working_ack())

    def test_empty_jev_decision_does_not_trigger_heuristics(self):
        self.jev.decision = {}
        self.say("Почему небо голубое?")
        self.assertEqual(self.agent.calls[-1]["decision"], {})
        self.assertEqual(self.direct.calls, [])

    def test_background_flag_job_and_state(self):
        st = self.registry.get("u1")
        st.last_full_answer = "старый полный ответ"
        st.oc_session = "sid-1"
        self.jev.decision = {}
        reply = self.say("проверь диск в фоне")
        self.assertEqual(reply, working_ack())
        self.assertEqual(self.agent.calls[-1]["command"], "проверь диск")
        self.assertTrue(st.background_task)
        self.assertTrue(st.silent_progress)
        self.assertTrue(st.force_telegram)
        self.assertEqual(st.last_full_answer, "")
        self.assertNotEqual(st.current_job_id, "")
        recent = self.jobs_svc.recent("u1")
        self.assertEqual(recent[0]["command"], "проверь диск")
        self.assertTrue(recent[0]["background"])
        self.assertEqual(recent[0]["status"], "running")
        self.assertEqual(str(recent[0]["id"]), st.current_job_id)

        st.busy = False
        self.say("в фоновом режиме проверь сервер")
        self.assertEqual(self.agent.calls[-1]["command"], "проверь сервер")
        self.assertTrue(st.background_task)
        self.assertEqual(len(self.jobs_svc.recent("u1")), 2)

        st.busy = False
        self.assertEqual(
            self.say("в фоне"),
            SpokenReply(answers.EMPTY_REQUEST_REPLY, False),
        )

        st.busy = True
        before_jev = len(self.jev.calls)
        before_agent = len(self.agent.calls)
        self.assertEqual(
            self.say("в фоне проверь диск"),
            SpokenReply(answers.BUSY_NEW_COMMAND_REPLY, False),
        )
        self.assertEqual(len(self.jev.calls), before_jev)
        self.assertEqual(len(self.agent.calls), before_agent)

    def test_cancel_task_command(self):
        st = self.registry.get("u1")
        st.busy = True
        st.oc_session = "sid-1"
        self.assertEqual(
            self.say("отмени задачу"),
            SpokenReply(answers.CANCELLING_REPLY, False),
        )
        self.assertTrue(st.cancel)
        self.assertEqual(self.opencode.interrupted, ["sid-1"])

        st.busy = False
        st.pending = PendingConfirmation("опасно", {})
        self.assertEqual(
            self.say("отмени задачу"),
            SpokenReply(answers.CANCELLED_PENDING_REPLY, False),
        )
        self.assertIsNone(st.pending)
        self.assertEqual(
            self.say("отмени задачу"),
            SpokenReply(answers.NOTHING_TO_CANCEL_REPLY, True),
        )

    def test_new_commands_work_while_busy(self):
        st = self.registry.get("u1")
        st.busy = True
        st.last_progress = "Работаю."
        self.assertEqual(
            self.say("что ты делаешь"),
            SpokenReply("Ещё работаю. Работаю.", False),
        )
        self.assertEqual(
            self.say("запомни важное"),
            SpokenReply(answers.MEMORY_REMEMBERED_REPLY, False),
        )
        self.assertIn("Включил тихий режим.", self.say("тихий режим").text)
        self.assertEqual(
            self.say("утренняя сводка"),
            SpokenReply("Сводка: morning.", False),
        )
        self.assertIn("За неделю:", self.say("статистика").text)
        self.assertEqual(
            self.say("подробнее"),
            SpokenReply(answers.DETAILS_NONE_REPLY, False),
        )
        self.assertEqual(self.agent.calls, [])
        self.assertEqual(self.jev.calls, [])


if __name__ == "__main__":
    unittest.main()
