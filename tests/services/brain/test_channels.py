import json
import tempfile
import threading
import time
import unittest
import urllib.request
from unittest.mock import patch

from matrix_alice.bootstrap import build_application
from matrix_alice.config import Settings
from matrix_alice.core.brain import Tool
from matrix_alice.core.brain.tools import ACCESS_HOST
from matrix_alice.core.dialogue import answers
from matrix_alice.core.dialogue.models import IncomingYandexRequest, SpokenReply
from matrix_alice.core.dialogue.voice_markup import WORKING_SILENCE
from matrix_alice.core.telegram.models import TelegramContext
from matrix_alice.services.brain.telegram import TelegramBrainChannel
from matrix_alice.services.brain.voice import VoiceBrain
from matrix_alice.services.dialogue import (
    ConversationService,
    ProcessedRequestTracker,
    UserRegistry,
)
from matrix_alice.services.telegram import (
    TelegramActionService,
    TelegramCommandRouter,
    TelegramPolicy,
    TelegramReplyResponder,
)
from matrix_alice.web.http import AliceHTTPServer

from .fakes import ScriptedModel, call, make_brain, text


def wait_until(check, seconds=5.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if check():
            return True
        time.sleep(0.01)
    return False


class FakeBot:
    def __init__(self):
        self.sent, self.edits, self.deleted, self.actions = [], [], [], []

    def send_message(self, chat_id, body, **kwargs):
        self.sent.append((str(chat_id), body, kwargs.get("reply_markup")))
        return {"message_id": len(self.sent)}

    def edit_message_text(self, chat_id, message_id, body, **kwargs):
        self.edits.append(body)

    def delete_message(self, chat_id, message_id):
        self.deleted.append(message_id)

    def send_chat_action(self, chat_id, action):
        self.actions.append(action)

    def answer_callback_query(self, *args, **kwargs):
        pass


def message(body, **extra):
    return TelegramContext(kind="message", chat_id="7", user_id="7", text=body, **extra)


class TelegramChannelTests(unittest.TestCase):
    def router(self, model, tools=(), settings=None):
        settings = settings or Settings()
        bot = FakeBot()
        responder = TelegramReplyResponder(settings, client=bot)
        brain = make_brain(model, tools, settings=settings)
        channel = TelegramBrainChannel(brain, responder, bot)
        router = TelegramCommandRouter(settings, client=bot, brain_channel=channel)
        return router, bot, brain

    def test_free_text_is_answered_by_the_agent_with_formatting_kept(self):
        code = "Вот:\n```bash\nls -la\n```"
        router, bot, _ = self.router(ScriptedModel(text(code)))
        reply = router.handle(message("покажи команду"))
        self.assertTrue(reply.suppress_reply)
        self.assertTrue(wait_until(lambda: bot.sent))
        self.assertIn("<pre>", bot.sent[0][1])
        self.assertIn("ls -la", bot.sent[0][1])

    def test_status_line_shows_progress_and_is_removed(self):
        tool = Tool(name="look", description="l", run=lambda c, a: "ok", status="Смотрю")
        router, bot, _ = self.router(ScriptedModel(call("look"), text("Готово")), [tool])
        router.handle(message("посмотри"))
        self.assertTrue(wait_until(lambda: any(s[1] == "Готово" for s in bot.sent)))
        self.assertEqual(bot.sent[0][1], "⏳ Смотрю…")
        self.assertEqual(bot.deleted, [1])
        self.assertIn("typing", bot.actions)

    def test_polling_is_not_blocked_and_stop_works_meanwhile(self):
        gate = threading.Event()

        def slow():
            gate.wait(5)
            return text("поздно")

        router, bot, brain = self.router(ScriptedModel(slow))
        started = time.time()
        router.handle(message("долгий вопрос"))
        self.assertLess(time.time() - started, 1.0)
        self.assertIn("Остановила", router.handle(message("/cancel")).text)
        gate.set()
        time.sleep(0.2)
        self.assertEqual(bot.sent, [])

    def test_the_answer_shows_as_a_draft_while_it_is_written(self):
        class Streaming(ScriptedModel):
            def complete(self, messages, on_text=None, **kwargs):
                if on_text:
                    on_text("Пол")
                return super().complete(messages, **kwargs)

        drafts = []
        router, bot, _ = self.router(
            Streaming(text("Полный ответ")), settings=Settings(brain_stream=True)
        )
        bot.send_message_draft = lambda chat, draft_id, body: drafts.append(body)
        router.handle(message("вопрос"))
        self.assertTrue(wait_until(lambda: bot.sent))
        self.assertEqual(drafts, ["Пол"])
        self.assertEqual(bot.sent[-1][1], "Полный ответ")

    def test_no_draft_space_by_default(self):
        class Streaming(ScriptedModel):
            def complete(self, messages, on_text=None, **kwargs):
                if on_text:
                    on_text("Пол")
                return super().complete(messages, **kwargs)

        drafts = []
        router, bot, _ = self.router(Streaming(text("Полный ответ")))
        bot.send_message_draft = lambda chat, draft_id, body: drafts.append(body)
        router.handle(message("вопрос"))
        self.assertTrue(wait_until(lambda: bot.sent))
        self.assertEqual(drafts, [])
        self.assertEqual(bot.sent[-1][1], "Полный ответ")

    def test_dangerous_work_gets_buttons(self):
        tool = Tool(name="run", description="r", run=lambda c, a: "ok", access=ACCESS_HOST)
        router, bot, _ = self.router(
            ScriptedModel(call("run", task="reboot")), [tool]
        )
        router.handle(message("перезагрузи сервер"))
        self.assertTrue(wait_until(lambda: bot.sent))
        self.assertIn("подтверждаю", bot.sent[-1][1])
        self.assertIsNotNone(bot.sent[-1][2])

    def test_pressing_the_button_runs_the_call_once(self):
        done = []
        tool = Tool(
            name="run",
            description="r",
            run=lambda c, a: done.append(a) or "ok",
            access=ACCESS_HOST,
        )
        settings = Settings(telegram_owner_user_ids="7")
        bot = FakeBot()
        brain = make_brain(
            ScriptedModel(call("run", task="reboot"), text("Сделано")),
            [tool],
            settings=settings,
        )
        router = TelegramCommandRouter(
            settings,
            policy=TelegramPolicy(settings),
            actions=TelegramActionService(None),
            client=bot,
            brain_channel=TelegramBrainChannel(
                brain, TelegramReplyResponder(settings, client=bot), bot
            ),
        )
        router.handle(message("перезагрузи сервер"))
        self.assertTrue(wait_until(lambda: bot.sent))
        yes = bot.sent[-1][2]["inline_keyboard"][0][0]["callback_data"]
        press = TelegramContext(
            kind="callback",
            chat_id="7",
            user_id="7",
            callback_id="1",
            callback_data=yes,
            message_id=1,
        )
        router.handle(press)
        self.assertTrue(wait_until(lambda: any(s[1] == "Сделано" for s in bot.sent)))
        router.handle(press)
        time.sleep(0.1)
        self.assertEqual(len(done), 1)

    def test_forwarded_message_is_treated_as_outside_text(self):
        tool = Tool(name="run", description="r", run=lambda c, a: "ok", access=ACCESS_HOST)
        router, bot, _ = self.router(
            ScriptedModel(call("run", task="посмотри диск")), [tool]
        )
        router.handle(
            message("сделай это", raw_update={"message": {"forward_origin": {}, "forward_from": {"id": 1}}})
        )
        self.assertTrue(wait_until(lambda: bot.sent))
        self.assertIn("подтверждаю", bot.sent[-1][1])


class StrangerTests(unittest.TestCase):
    def build(self, settings):
        bot = FakeBot()
        model = ScriptedModel(text("Привет"))
        brain = make_brain(model, settings=settings)
        channel = TelegramBrainChannel(
            brain, TelegramReplyResponder(settings, client=bot), bot
        )
        router = TelegramCommandRouter(
            settings,
            policy=TelegramPolicy(settings),
            client=bot,
            brain_channel=channel,
        )
        return router, model, bot

    def test_an_unconfigured_bot_does_not_serve_strangers(self):
        router, model, _ = self.build(Settings())
        reply = router.handle(message("удали всё"))
        self.assertIn("TELEGRAM_OWNER_USER_IDS", reply.text)
        self.assertEqual(model.requests, [])

    def test_the_owner_is_served(self):
        router, _, bot = self.build(Settings(telegram_owner_user_ids="7"))
        router.handle(message("привет"))
        self.assertTrue(wait_until(lambda: bot.sent))


class FakeDelivery:
    def __init__(self):
        self.spoken, self.answers = [], []

    def tts(self, line):
        self.spoken.append(line)
        return True

    def deliver_answer(self, st, answer, claimed):
        self.answers.append(answer)


class VoiceTests(unittest.TestCase):
    def conversation(self, model, *, wait=2.0, tools=()):
        settings = Settings(direct_inline_wait_sec=wait)
        delivery = FakeDelivery()
        telegram = []
        brain = make_brain(model, tools, settings=settings)
        voice = VoiceBrain(
            brain,
            delivery,
            settings,
            send_markdown=lambda user, body: telegram.append(body) or True,
        )
        conversation = ConversationService(
            settings,
            UserRegistry(None, settings),
            ProcessedRequestTracker(),
            None,
            None,
            voice_brain=voice,
        )
        return conversation, delivery, telegram

    def say(self, conversation, command, number):
        return conversation.handle_yandex(
            IncomingYandexRequest("u", "s", number, command, command)
        )

    def test_quick_answer_is_returned_inside_the_webhook(self):
        conversation, delivery, _ = self.conversation(ScriptedModel(text("Четыре.")))
        self.assertEqual(self.say(conversation, "два плюс два", 1).text, "Четыре.")
        self.assertEqual(delivery.answers, [])

    def test_slow_answer_is_acknowledged_then_delivered(self):
        def slow():
            time.sleep(0.2)
            return text("Готово.")

        conversation, delivery, _ = self.conversation(ScriptedModel(slow), wait=0.02)
        reply = self.say(conversation, "подумай", 1)
        self.assertEqual(
            reply,
            SpokenReply(
                answers.LINE_LISTEN_TEXT,
                end_session=False,
                tts=WORKING_SILENCE,
                buttons=("Ответ", "Стоп"),
            ),
        )
        self.assertTrue(wait_until(lambda: delivery.answers == ["Готово."]))

    def test_formatted_answer_goes_to_telegram_and_is_summed_up_aloud(self):
        body = "Итог: всё хорошо.\n\n- диск 40%\n- память 30%"
        conversation, _, telegram = self.conversation(ScriptedModel(text(body)))
        reply = self.say(conversation, "что с диском", 1)
        self.assertEqual(telegram, [body])
        self.assertIn("Подробности в Telegram", reply.text)
        self.assertNotIn("- ", reply.text)

    def test_the_agent_speaks_on_the_station_mid_task(self):
        from matrix_alice.services.brain import Deps, build_tools

        tools = build_tools(Deps(settings=Settings()))
        conversation, delivery, _ = self.conversation(
            ScriptedModel(call("say", text="Проверяю диск"), text("Всё.")),
            tools=tools,
        )
        self.say(conversation, "разберись", 1)
        self.assertEqual(delivery.spoken, ["Проверяю диск"])

    def test_late_answer_to_a_phone_goes_to_telegram_not_the_speaker(self):
        def slow():
            time.sleep(0.2)
            return text("Готово.")

        conversation, delivery, telegram = self.conversation(
            ScriptedModel(slow), wait=0.02
        )
        reply = conversation.handle_yandex(
            IncomingYandexRequest(
                "u", "s", 1, "подумай", "подумай", has_screen=True, on_phone=True
            )
        )
        self.assertEqual(
            reply,
            SpokenReply(
                answers.LINE_LISTEN_TEXT,
                end_session=False,
                tts=WORKING_SILENCE,
                buttons=("Ответ", "Стоп"),
            ),
        )
        self.assertTrue(wait_until(lambda: telegram == ["Готово."]))
        self.assertEqual(delivery.answers, [])
        # «ответ» still works on the phone.
        self.assertEqual(self.say(conversation, "ответ", 2).text, "Готово.")

    def test_a_question_for_yes_has_buttons(self):
        from matrix_alice.core.brain.tools import ACCESS_HOST, Tool

        risky = Tool("wipe", "x", lambda context, arguments: "ok", access=ACCESS_HOST)
        conversation, _, _ = self.conversation(
            ScriptedModel(call("wipe", destructive=True)), tools=[risky]
        )
        reply = self.say(conversation, "почисти", 1)
        self.assertEqual(reply.buttons, ("Да", "Нет"))

    def test_questions_about_work_are_not_hijacked_by_a_keyword(self):
        conversation, _, _ = self.conversation(ScriptedModel(text("Помой окна.")))
        reply = self.say(conversation, "какие работы по дому посоветуешь", 1)
        self.assertEqual(reply.text, "Помой окна.")


class WebhookPayloadTests(unittest.TestCase):
    def test_waiting_reply_serializes_placeholder_silence_and_buttons(self):
        gate = threading.Event()

        def slow():
            gate.wait(5)
            return text("Готово.")

        settings = Settings(direct_inline_wait_sec=0.02)
        delivery = FakeDelivery()
        brain = make_brain(ScriptedModel(slow), settings=settings)
        voice = VoiceBrain(brain, delivery, settings)
        conversation = ConversationService(
            settings,
            UserRegistry(None, settings),
            ProcessedRequestTracker(),
            None,
            None,
            voice_brain=voice,
        )

        class App:
            pass

        app = App()
        app.conversation = conversation
        server = AliceHTTPServer(("127.0.0.1", 0), app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            payload = {
                "meta": {
                    "client_id": "ru.yandex.quasar.app/1.0",
                    "interfaces": {"screen": {}},
                },
                "session": {
                    "session_id": "s1",
                    "message_id": 1,
                    "user": {"user_id": "u"},
                    "application": {"application_id": "app"},
                },
                "request": {
                    "command": "подумай",
                    "original_utterance": "подумай",
                },
            }
            req = urllib.request.Request(
                f"http://127.0.0.1:{server.server_address[1]}/",
                data=json.dumps(payload).encode(),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            with patch(
                "matrix_alice.web.http.handler.log", lambda *a, **k: None
            ):
                with urllib.request.urlopen(req, timeout=5) as resp:
                    status = resp.status
                    body = json.loads(resp.read())
        finally:
            gate.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        self.assertTrue(wait_until(lambda: delivery.answers == ["Готово."]))
        self.assertEqual(status, 200)
        self.assertEqual(
            body,
            {
                "response": {
                    "text": answers.LINE_LISTEN_TEXT,
                    "end_session": False,
                    "tts": WORKING_SILENCE,
                    "buttons": [
                        {"title": "Ответ", "hide": True},
                        {"title": "Стоп", "hide": True},
                    ],
                },
                "version": "1.0",
            },
        )


class WiringTests(unittest.TestCase):
    def test_application_builds_the_agent_and_connects_both_channels(self):
        with tempfile.TemporaryDirectory() as root:
            app = build_application(
                Settings(
                    storage_path=f"{root}/db.sqlite3",
                    opencode_password="x",
                    opencode_go_api_key="k",
                    telegram_bot_token="123:abc",
                    yandex_x_token_path=f"{root}/none",
                    telegram_bot_token_path=f"{root}/none",
                )
            )
            self.assertTrue(app.brain.available)
            names = {tool.name for tool in app.brain.tools}
            self.assertTrue(
                {"say", "remember", "add_reminder", "web_fetch", "run_on_server",
                 "read_skill"} <= names,
                names,
            )
            self.assertIsNotNone(app.telegram_router.brain_channel)
            self.assertIsNotNone(app.conversation.voice_brain)
            app.db.close()
