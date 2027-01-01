"""The rebuilt bot, driven the way a chat drives it."""

import time
import unittest
from types import SimpleNamespace

from matrix_alice.core.telegram.language import detect_language
from matrix_alice.core.telegram.models import TelegramReply
from matrix_alice.services.telegram.panels import SPEAKER_COMMANDS, Panels
from tests.services.telegram.test_router import RouterFixture

CYRILLIC = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"


def labels(reply):
    return [button[0] for row in reply.buttons for button in row if isinstance(button, tuple)]


def data(reply):
    return [button[1] for row in reply.buttons for button in row if isinstance(button, tuple)]


def has_cyrillic(text):
    return any(char in CYRILLIC for char in text.lower())


class LanguageTests(unittest.TestCase):
    def test_detection(self):
        self.assertEqual(detect_language("turn on something"), "en")
        self.assertEqual(detect_language("включи что-нибудь"), "ru")
        self.assertEqual(detect_language("включи Pink Floyd"), "ru")
        self.assertEqual(detect_language("what does привет mean"), "en")
        self.assertEqual(detect_language("ok"), "")
        self.assertEqual(detect_language("/status 123"), "")


class EnglishChatTests(RouterFixture):
    def english(self, text, **overrides):
        return self.cmd(text, language_code="en", **overrides)

    def press(self, value):
        return self.callback(value, language_code="en")

    def test_every_screen_is_english_and_can_go_back(self):
        start = self.english("/start", sender_name="Sam")
        self.assertIn("Hi, Sam!", start.text)
        for name in Panels.PANELS:
            reply = self.press(f"p:{name}")
            self.assertEqual(reply.edit_message_id, 20, name)
            # The assistant keeps whatever name its owner gave it.
            text = reply.text.replace(self.settings.assistant_name, "")
            self.assertFalse(has_cyrillic(text), (name, reply.text))
            for label in labels(reply):
                self.assertFalse(has_cyrillic(label), (name, label))
            for value in data(reply):
                self.assertLessEqual(len(value.encode()), 64)
            if name != "home":
                self.assertIn("p:home", data(reply), name)
        # The answer-length screen sits inside settings, not on the home screen.
        for name in Panels.PANELS[1:]:
            if name != "style":
                self.assertIn(f"p:{name}", data(start))
        self.assertIn("p:style", data(self.press("p:settings")))

    def test_the_language_of_the_last_message_wins(self):
        self.cmd("привет", language_code="en")
        self.assertTrue(has_cyrillic(self.cmd("/menu", language_code="en").text))
        self.cmd("hello there", language_code="ru")
        self.assertFalse(has_cyrillic(self.cmd("/help", language_code="ru").text))

    def test_speaker_buttons_send_the_command_without_the_model(self):
        panel = self.english("/music")
        self.assertIn("spk:next", data(panel))
        for action, phrase in SPEAKER_COMMANDS.items():
            reply = self.press(f"spk:{action}")
            self.assertTrue(reply.suppress_reply)
            self.assertEqual(reply.toast, "Sent to the speaker")
            self.assertEqual(self.speaker.commands[-1], phrase)
        self.assertEqual(self.conversation.requests, [])

    def test_a_silent_speaker_is_reported(self):
        self.speaker.works = False
        reply = self.press("spk:stop")
        self.assertEqual(reply.toast, "Couldn't reach the speaker")
        self.assertTrue(reply.show_alert)
        self.assertIn("Couldn't", self.english("/music play jazz").text)

    def test_strangers_cannot_use_the_speaker(self):
        self.make_router(telegram_access_mode="open", telegram_allowed_user_ids="")
        stranger = dict(chat_id="555", user_id="555")
        self.callback("spk:up", **stranger)
        self.cmd("/music включи джаз", **stranger)
        panel = self.callback("p:speaker", **stranger)
        self.assertTrue(panel.suppress_reply)
        self.assertTrue(panel.show_alert)
        self.assertEqual(self.speaker.commands, [])

    def test_voice_mode_is_chosen_with_a_button(self):
        self.voice.tts_configured = True
        self.assertIn("set:voice:on", data(self.press("p:settings")))
        reply = self.press("set:voice:on")
        self.assertEqual(reply.toast, "Saved")
        self.assertEqual(self.agent_settings.values["voice_replies"], "on")
        self.assertIn("always voice", reply.text)

    def test_today_and_memory_show_what_is_stored(self):
        self.english("/remind add через час проверить почту")
        self.english("/tasks add buy milk")
        today = self.english("/today")
        self.assertIn("buy milk", today.text)
        self.assertIn("проверить почту", today.text)
        self.memory_store.add_fact("tg:100", "likes jazz")
        self.assertIn("likes jazz", self.press("p:memory").text)

    def test_a_read_only_user_cannot_open_what_they_cannot_run(self):
        self.make_router(telegram_allowed_user_ids="300")
        self.telegram_store.set_chat_role("300", "readonly")
        guest = dict(chat_id="300", user_id="300")
        for name in ("todos", "reminders", "speaker"):
            reply = self.callback(f"p:{name}", **guest)
            self.assertTrue(reply.suppress_reply, name)
        self.assertFalse(self.callback("p:server", **guest).suppress_reply)

    def test_work_offers_results_and_a_stop_button(self):
        self.jobs.recent_items = [{"id": "7", "command": "check disk", "status": "done"}]
        self.monitor.active = [{"id": "ses_1", "title": "Deploy"}]
        reply = self.press("p:work")
        self.assertIn("check disk", reply.text)
        self.assertIn("Deploy", reply.text)
        self.assertIn("📄 Result #7", labels(reply))
        self.assertIn("sessions:stop_all", data(reply))

    def test_the_watch_screen_is_the_owners_and_can_be_paused(self):
        state = {"paused": False}
        asked = []

        class FakeWatch:
            enabled = True

            def user_id(self):
                return "tg:100"

            def set_paused(self, value):
                state["paused"] = value

            def status(self, language):
                return {
                    "enabled": True,
                    "paused": state["paused"],
                    "watching": ["mail"],
                    "instructions": False,
                    "last_at": None,
                    "model_ok": True,
                    "problems": [],
                }

            def check(self, *, asked_for=None, **kwargs):
                asked.append(kwargs)
                return ""

        self.router.brain_channel = SimpleNamespace(
            available=False,
            brain=SimpleNamespace(watch=FakeWatch()),
            send=lambda chat, text: asked.append(text),
        )
        screen = self.press("p:watch")
        self.assertIn("set:watch:off", data(screen))
        paused = self.press("set:watch:off")
        self.assertIn("Paused", paused.text)
        self.assertIn("set:watch:on", data(paused))
        self.assertEqual(self.press("set:watch:now").toast, "Checking…")
        for _ in range(100):
            if "Nothing needs you right now." in asked:
                break
            time.sleep(0.02)
        self.assertIn("Nothing needs you right now.", asked)
        other = dict(chat_id="555", user_id="555")
        self.assertTrue(self.callback("p:watch", **other).suppress_reply)
        self.assertTrue(self.callback("set:watch:on", **other).suppress_reply)
        self.assertTrue(state["paused"])

    def test_unknown_command(self):
        reply = self.english("/nothing")
        self.assertIsInstance(reply, TelegramReply)
        self.assertIn("/help", reply.text)
        self.assertFalse(has_cyrillic(reply.text))


if __name__ == "__main__":
    unittest.main()
