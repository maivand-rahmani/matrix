"""Everything that needs a choice is a button, and screens are one tap away."""

import unittest
from types import SimpleNamespace

from matrix_alice.core.brain.tools import ToolContext
from matrix_alice.services.brain import toolbox
from matrix_alice.services.miniapp import MiniApp
from matrix_alice.services.telegram.panels import keyboard_panel, speaker_rejects
from tests.services.telegram.test_router import RouterFixture


class FakeSender:
    def __init__(self):
        self.actions, self.sent, self.cleared = [], [], []

    def send_chat_action(self, chat_id, action):
        self.actions.append((chat_id, action))

    def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text, kwargs))
        return {"message_id": 1}

    def edit_message_reply_markup(self, chat_id, message_id, reply_markup=None):
        self.cleared.append((chat_id, message_id))


def data(reply):
    return [b[1] for row in reply.buttons for b in row if isinstance(b, tuple)]


class ScreenTests(RouterFixture):
    def setUp(self):
        super().setUp()
        self.router_client = FakeSender()
        self.make_router()

    def test_style_without_a_word_is_a_choice_of_buttons(self):
        reply = self.cmd("/style")
        self.assertNotIn("Использование", reply.text)
        self.assertIn("set:style:short", data(reply))
        after = self.callback("set:style:short")
        self.assertIn("коротко", after.text)
        self.assertEqual(after.edit_message_id, 20)
        self.assertIn(("set:style:short"), data(after))

    def test_a_command_missing_its_text_opens_the_screen(self):
        for command, back in (
            ("/tasks add", "p:todos"),
            ("/result", "p:work"),
            ("/memory add", "p:memory"),
        ):
            reply = self.cmd(command)
            self.assertNotIn("Использование", reply.text, command)
            self.assertIn(back, data(reply), command)

    def test_the_bottom_keyboard_is_installed_once_and_opens_screens(self):
        self.cmd("/ping")
        self.cmd("/ping")
        self.assertEqual(len(self.router_client.sent), 1)
        markup = self.router_client.sent[0][2]["reply_markup"]
        self.assertTrue(markup["is_persistent"])
        labels = [b["text"] for row in markup["keyboard"] for b in row]
        self.assertTrue(all(keyboard_panel(label) for label in labels))
        reply = self.cmd("✅ Дела")
        self.assertIn("Дела", reply.text)
        self.assertEqual(self.conversation.requests, [])
        self.callback("set:keyboard:off")
        self.assertEqual(
            self.router_client.sent[-1][2]["reply_markup"], {"remove_keyboard": True}
        )
        self.cmd("/ping")
        self.assertEqual(len(self.router_client.sent), 2)  # stays removed

    def test_strangers_and_groups_get_no_keyboard(self):
        self.cmd("/ping", chat_id="300", user_id="300")
        self.cmd("/ping", chat_id="-5", chat_type="group")
        self.assertEqual(self.router_client.sent, [])

    def test_home_says_when_alice_refuses_everything(self):
        self.assertTrue(speaker_rejects(self.settings))
        self.assertIn("WEBHOOK_SKILL_ID", self.cmd("/menu").text)
        self.make_router(webhook_skill_id="abc")
        self.assertNotIn("WEBHOOK_SKILL_ID", self.cmd("/menu").text)

    def test_miniapp_button_is_only_added_for_the_owner_in_private(self):
        app = SimpleNamespace(url="https://example.org/app", owners=lambda: {"100"})
        self.router.miniapp = app
        home = self.cmd("/menu")
        self.assertEqual(
            home.buttons[0],
            [{
                "text": "✨ Открыть приложение",
                "web_app": {"url": "https://example.org/app?s=today"},
            }],
        )
        weather = self.cmd("/weather")
        self.assertEqual(
            weather.buttons[0],
            [{
                "text": "✨ Открыть в приложении",
                "web_app": {"url": "https://example.org/app?s=weather"},
            }],
        )
        for reply in (
            self.cmd("/menu", chat_id="-5", chat_type="group"),
            self.cmd("/menu", chat_id="300", chat_type="private", user_id="300"),
        ):
            self.assertFalse(
                any("web_app" in button for row in reply.buttons for button in row)
            )

    def test_miniapp_button_is_not_added_without_url_or_ownership(self):
        self.router.miniapp = SimpleNamespace(url="", owners=lambda: {"100"})
        reply = self.cmd("/menu")
        self.assertFalse(
            any("web_app" in button for row in reply.buttons for button in row)
        )
        self.router.miniapp = SimpleNamespace(
            url="https://example.org/app", owners=lambda: {"999"}
        )
        reply = self.cmd("/menu")
        self.assertFalse(
            any("web_app" in button for row in reply.buttons for button in row)
        )

    def test_miniapp_button_uses_resolved_owner_ids(self):
        self.make_router(
            telegram_owner_user_ids="200",
            telegram_chat_id="100",
            telegram_alert_chat_id="300",
            telegram_miniapp_url="https://example.org/app",
        )
        self.router.miniapp = MiniApp(self.router, self.settings, "1:abc")
        owner = self.cmd("/menu", chat_id="200", user_id="200")
        self.assertIn(
            {
                "text": "✨ Открыть приложение",
                "web_app": {"url": "https://example.org/app?s=today"},
            },
            owner.buttons[0],
        )
        for chat_id in ("100", "300"):
            reply = self.cmd(
                "/menu", chat_id=chat_id, user_id=chat_id
            )
            self.assertFalse(
                any("web_app" in button for row in reply.buttons for button in row)
            )


class ChoiceTests(RouterFixture):
    def setUp(self):
        super().setUp()
        self.router_client = FakeSender()
        self.make_router()
        self.asked = []
        self.pending = False
        self.router.brain_channel = SimpleNamespace(
            available=True,
            brain=SimpleNamespace(waiting_confirmation=lambda user: self.pending),
            handle=lambda ctx, user, text, **kw: self.asked.append((text, kw["untrusted"])),
        )

    def test_a_choice_is_sent_like_a_typed_answer(self):
        reply = self.callback("say:Чинить")
        self.assertEqual(reply.toast, "Чинить")
        self.callback("sayu:Да")
        self.assertEqual(self.asked, [("Чинить", False), ("Да", True)])
        self.assertTrue(self.router_client.cleared)

    def test_an_old_choice_cannot_answer_a_confirmation(self):
        self.pending = True
        self.callback("say:Да")
        self.assertEqual(self.asked, [])

    def test_only_a_few_short_options_become_buttons(self):
        tool = next(
            t
            for t in toolbox.build_tools(toolbox.Deps(settings=self.settings))
            if t.name == "offer_choices"
        )
        context = ToolContext(user_id="tg:1", channel="telegram", extra={})
        tool.run(context, {"options": "Чинить | Отложить"})
        self.assertEqual(context.extra["choices"], ["Чинить", "Отложить"])
        context.extra.clear()
        tool.run(context, {"options": "только один"})
        tool.run(context, {"options": "да|" + "очень длинный вариант " * 3})
        self.assertEqual(context.extra, {})
        spoken = ToolContext(user_id="u", channel="yandex", extra={})
        tool.run(spoken, {"options": "да|нет"})
        self.assertEqual(spoken.extra, {})


if __name__ == "__main__":
    unittest.main()
