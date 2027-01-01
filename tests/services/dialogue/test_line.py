"""The direct line: the skill stays open and the server calls back."""

import time
import unittest

from matrix_alice.config import Settings
from matrix_alice.core.dialogue import answers
from matrix_alice.core.dialogue.models import IncomingYandexRequest
from matrix_alice.core.dialogue.voice_markup import (
    WORKING_SILENCE,
    WORKING_SOUND,
    build_tts,
)
from matrix_alice.services.brain.voice import VoiceBrain
from matrix_alice.services.dialogue import (
    ConversationService,
    ProcessedRequestTracker,
    UserRegistry,
)
from matrix_alice.services.dialogue.delivery import DeliveryService
from matrix_alice.services.dialogue.line import Line
from matrix_alice.web.yandex.protocol import parse_yandex_request
from tests.services.brain.fakes import ScriptedModel, make_brain, text
from tests.services.brain.test_channels import FakeDelivery, wait_until


class FakeTimer:
    def __init__(self, seconds, run, args=(), kwargs=None):
        self.seconds, self.run, self.args = seconds, run, args
        self.kwargs = kwargs or {}
        self.cancelled = False
        self.daemon = False

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True

    def fire(self):
        self.run(*self.args, **self.kwargs)


class LineFixture(unittest.TestCase):
    def build(self, model, *, wait=2.0, **overrides):
        settings = Settings(direct_inline_wait_sec=wait, **overrides)
        self.sent, self.timers = [], []

        def send(command):
            self.sent.append(command)
            return True

        def timer(*args, **kwargs):
            made = FakeTimer(*args, **kwargs)
            self.timers.append(made)
            return made

        self.line = Line(settings, send, timer=timer)
        self.delivery = FakeDelivery()
        self.telegram = []
        voice = VoiceBrain(
            make_brain(model, settings=settings),
            self.delivery,
            settings,
            send_markdown=lambda user, body: self.telegram.append(body) or True,
            line=self.line,
        )
        self.conversation = ConversationService(
            settings,
            UserRegistry(None, settings),
            ProcessedRequestTracker(),
            None,
            None,
            voice_brain=voice,
            line=self.line,
        )
        self.number = 0

    def say(self, command, *, new=False, **extra):
        self.number += 1
        return self.conversation.handle_yandex(
            IncomingYandexRequest(
                "u", "s", self.number, command, command, new_session=new, **extra
            )
        )

    def planned(self):
        return [t for t in self.timers if not t.cancelled]


class LineTests(LineFixture):
    def test_off_by_default_nothing_is_planned(self):
        self.build(ScriptedModel(text("Четыре.")))
        self.say("два плюс два")
        self.assertEqual(self.timers, [])

    def test_opening_listens_again_a_few_times_then_rests(self):
        self.build(ScriptedModel(), line_listen_rounds=2)
        reply = self.say("прямая линия")
        self.assertEqual(reply.text, answers.LINE_ON_REPLY)
        self.assertFalse(reply.end_session)
        for _ in range(2):
            (timer,) = self.planned()
            timer.fire()
            timer.cancel()
            self.assertEqual(self.sent[-1], "скажи ии агенту связь")
            quiet = self.say("связь")
            self.assertFalse(quiet.end_session)
            self.assertEqual(quiet.tts, WORKING_SOUND)
        self.assertEqual(self.planned(), [])

    def test_thanks_keeps_the_line_and_goodbye_closes_it(self):
        self.build(ScriptedModel())
        self.say("прямая линия")
        self.assertFalse(self.say("спасибо").end_session)
        self.assertFalse(self.say("стоп").end_session)
        self.assertTrue(self.say("выход").end_session)
        self.assertEqual(self.planned(), [])

    def test_a_long_answer_is_read_to_the_end(self):
        body = " ".join(f"Предложение номер {n}." for n in range(90))
        self.build(ScriptedModel(text(body)))
        self.say("прямая линия")
        heard = [self.say("расскажи всё").text]
        for _ in range(6):
            self.planned()[-1].fire()
            part = self.say("связь").text
            if part == answers.LINE_LISTEN_TEXT:
                break
            heard.append(part)
        self.assertGreater(len(heard), 1)
        spoken = " ".join(heard)
        self.assertIn("Предложение номер 0.", spoken)
        self.assertIn("Предложение номер 89.", spoken)

    def test_speaking_drops_what_was_left_to_read(self):
        body = " ".join(f"Предложение номер {n}." for n in range(90))
        self.build(ScriptedModel(text(body), text("Хорошо.")))
        self.say("прямая линия")
        self.say("расскажи всё")
        self.say("хватит читать давай другое")
        self.assertEqual(self.line.next_part("u"), "")

    def test_a_slow_answer_rings_the_speaker_and_is_read(self):
        def slow():
            time.sleep(0.2)
            return text("Готово.")

        self.build(ScriptedModel(slow), wait=0.02)
        self.say("прямая линия")
        reply = self.say("подумай")
        self.assertEqual(reply.text, answers.LINE_LISTEN_TEXT)
        self.assertEqual(reply.tts, WORKING_SILENCE)
        self.assertFalse(reply.end_session)
        self.assertTrue(wait_until(lambda: self.sent == ["скажи ии агенту связь"]))
        self.assertEqual(self.delivery.answers, [])
        self.assertEqual(self.say("связь").text, "Готово.")

    def test_a_call_after_the_person_left_ends_quietly(self):
        self.build(ScriptedModel())
        self.say("прямая линия")
        reply = self.say("связь", new=True)
        self.assertTrue(reply.end_session)
        self.assertFalse(self.line.is_on("u"))
        self.assertEqual(self.planned(), [])

    def test_a_phone_cannot_open_the_line(self):
        self.build(ScriptedModel())
        reply = self.say("прямая линия", has_screen=True, on_phone=True)
        self.assertEqual(reply.text, answers.LINE_NO_SPEAKER_REPLY)
        self.assertEqual(self.timers, [])

    def test_our_own_speaker_command_is_let_through_to_alice(self):
        class Station:
            available = True

            def __init__(self):
                self.commands = []

            def send_command(self, command):
                self.commands.append(command)

        self.build(ScriptedModel())
        station = Station()
        delivery = DeliveryService(station, Settings())
        self.line.delivery = delivery
        self.say("прямая линия")
        delivery.command("включи джаз")
        reply = self.say("включи джаз")
        self.assertTrue(reply.end_session)
        self.planned()[-1].fire()
        self.assertEqual(station.commands, ["включи джаз", "включи джаз"])
        self.assertEqual(delivery.take_sent("включи джаз"), "")


class ProtocolTests(unittest.TestCase):
    def test_a_new_session_is_read_from_the_request(self):
        data = {"session": {"new": True}, "request": {"command": "связь"}}
        self.assertTrue(parse_yandex_request(data).new_session)

    def test_a_sound_can_be_said_alone(self):
        self.assertEqual(build_tts(WORKING_SOUND), WORKING_SOUND.strip())


if __name__ == "__main__":
    unittest.main()
