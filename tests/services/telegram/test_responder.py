import unittest

from matrix_alice.config import Settings
from matrix_alice.core.telegram.models import (
    TelegramAttachment,
    TelegramContext,
    TelegramReply,
)
from matrix_alice.services.telegram.responder import TelegramReplyResponder


class FakeClient:
    def __init__(self):
        self.calls = []
        self.fail_send_message_typeerror = False
        self.fail_document = False
        self.fail_rich = False
        self.raise_edit = None
        self.raise_callback = False

    def send_message(self, chat_id, text, **kwargs):
        if self.fail_send_message_typeerror:
            raise TypeError("unsupported kwarg")
        self.calls.append(("send_message", chat_id, text, kwargs))
        return [{"message_id": len(self.calls)}]

    def send_text(self, chat_id, text, **kwargs):
        self.calls.append(("send_text", chat_id, text, kwargs))
        return [{"message_id": len(self.calls)}]

    def edit_message_text(self, chat_id, message_id, text, **kwargs):
        if self.raise_edit is not None:
            raise self.raise_edit
        self.calls.append(("edit_message_text", chat_id, message_id, text, kwargs))
        return True

    def edit_message_reply_markup(self, chat_id, message_id, **kwargs):
        if self.raise_edit is not None:
            raise self.raise_edit
        self.calls.append(("edit_message_reply_markup", chat_id, message_id, kwargs))
        return True

    def delete_message(self, chat_id, message_id):
        self.calls.append(("delete_message", chat_id, message_id))
        return True

    def answer_callback_query(self, callback_id, text=None, **kwargs):
        if self.raise_callback:
            raise RuntimeError("callback failed")
        self.calls.append(("answer_callback_query", callback_id, text, kwargs))
        return True

    def send_document(self, chat_id, filename, content, **kwargs):
        if self.fail_document:
            raise RuntimeError("doc failed")
        self.calls.append(("send_document", chat_id, filename, content, kwargs))
        return True

    def send_voice(self, chat_id, filename, content, **kwargs):
        self.calls.append(("send_voice", chat_id, filename, content, kwargs))
        return True

    def send_rich_message(self, chat_id, **kwargs):
        if self.fail_rich:
            raise RuntimeError("rich failed")
        self.calls.append(("send_rich_message", chat_id, kwargs))
        return True


class FakeStore:
    def __init__(self):
        self.disabled = []

    def set_notifications_enabled(self, chat_id, enabled):
        self.disabled.append((chat_id, enabled))


class ResponderTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.store = FakeStore()
        self.settings = Settings()

    def ctx(self, **overrides):
        base = dict(
            kind="message",
            chat_id="123",
            user_id="123",
            message_id=10,
        )
        base.update(overrides)
        return TelegramContext(**base)

    def test_callback_answer_and_suppress(self):
        responder = TelegramReplyResponder(
            self.settings, client=self.client, store=self.store
        )
        ctx = self.ctx(
            kind="callback",
            callback_id="cb1",
            callback_data="menu",
            message_id=55,
        )
        ok = responder.deliver(
            ctx,
            TelegramReply(
                toast=" Готово ", show_alert=True, suppress_reply=True
            ),
        )
        self.assertTrue(ok)
        self.assertEqual(
            self.client.calls,
            [("answer_callback_query", "cb1", "Готово", {"show_alert": True})],
        )

        # Without callback_id no answer is attempted; edit is still delivered.
        self.client.calls.clear()
        resolver = TelegramReplyResponder(self.settings, client=self.client)
        change = TelegramReply(text="<b>ok</b>", parse_mode="HTML", edit_text=True)
        self.assertTrue(resolver.deliver(self.ctx(kind="callback"), change))
        name, chat, mid, text, kwargs = self.client.calls[-1]
        self.assertEqual((name, chat, mid, text), ("edit_message_text", "123", 10, "<b>ok</b>"))
        self.assertEqual(kwargs["parse_mode"], "HTML")

    def test_delete_only_callback_and_delete_plus_text(self):
        responder = TelegramReplyResponder(self.settings, client=self.client)
        ctx = self.ctx(kind="callback", callback_id="cb")
        self.assertTrue(
            responder.deliver(ctx, TelegramReply(delete_message_id=7))
        )
        self.assertEqual(self.client.calls[-1], ("delete_message", "123", 7))
        self.client.calls.clear()
        self.assertTrue(
            responder.deliver(
                self.ctx(), TelegramReply(text="after", delete_message_id=8)
            )
        )
        self.assertEqual(self.client.calls[0], ("delete_message", "123", 8))
        self.assertEqual(self.client.calls[1][0], "send_message")

    def test_edit_markup_only_and_not_modified_error(self):
        responder = TelegramReplyResponder(self.settings, client=self.client)
        callback = {"inline_keyboard": [[{"text": "x", "callback_data": "y"}]]}
        self.assertTrue(
            responder.deliver(
                self.ctx(),
                TelegramReply(
                    text="", buttons=[[("x", "y")]], edit_text=True,
                    edit_message_id=4,
                ),
            )
        )
        self.assertEqual(self.client.calls[-1][0], "edit_message_reply_markup")
        self.assertEqual(self.client.calls[-1][3], {"reply_markup": callback})

        self.client.calls.clear()
        self.client.raise_edit = RuntimeError("message is not modified")
        self.assertTrue(
            responder.deliver(
                self.ctx(),
                TelegramReply(text="same", edit_text=True, edit_message_id=4),
            )
        )
        self.assertTrue(
            responder.deliver(
                self.ctx(),
                TelegramReply(
                    text="", edit_text=True, edit_message_id=4,
                    buttons=[[("x", "y")]],
                ),
            )
        )

    def test_text_splitting_reply_to_and_typeerror_fallback(self):
        responder = TelegramReplyResponder(self.settings, client=self.client)
        long_text = " ".join("слово" for _ in range(1200))
        self.assertTrue(
            responder.deliver(self.ctx(), TelegramReply(text=long_text))
        )
        sends = [c for c in self.client.calls if c[0] == "send_message"]
        self.assertGreater(len(sends), 1)
        self.assertEqual(sends[0][3]["reply_to_message_id"], 10)
        self.assertIsNone(sends[1][3]["reply_to_message_id"])

        self.client.calls.clear()
        self.client.fail_send_message_typeerror = True
        self.assertTrue(
            responder.deliver(
                self.ctx(), TelegramReply(text="legacy", parse_mode="HTML")
            )
        )
        self.assertEqual(self.client.calls[-1][0], "send_text")
        self.assertEqual(self.client.calls[-1][3]["parse_mode"], "HTML")

    def test_voice_and_files_and_blocked_error_store(self):
        responder = TelegramReplyResponder(
            self.settings, client=self.client, store=self.store
        )
        reply = TelegramReply(
            text="Голосовой ответ",
            voice=TelegramAttachment(
                filename="reply.ogg",
                content=b"OggS",
                mime_type="audio/ogg",
                duration=3,
            ),
            files=[
                {"filename": "a.txt", "content": b"x"},
                TelegramAttachment(filename="b.txt", content=b"y"),
                "ignored",
            ],
        )
        self.assertTrue(responder.deliver(self.ctx(), reply))
        names = [c[0] for c in self.client.calls]
        self.assertEqual(names[0], "send_voice")
        self.assertEqual(self.client.calls[0][4]["caption"], "Голосовой ответ")
        self.assertEqual(names.count("send_document"), 2)

        class BlockedError(Exception):
            @property
            def is_bot_blocked(self):
                return True

        self.client.calls.clear()
        self.client.fail_rich = True
        self.client.raise_edit = None
        # Simulate blocked document error.
        self.client.fail_document = True
        self.client.fail_document = False

        class FailDocClient(FakeClient):
            def send_document(self, *args, **kwargs):
                raise BlockedError("blocked")

        blocked_client = FailDocClient()
        blocked = TelegramReplyResponder(
            self.settings, client=blocked_client, store=self.store
        )
        self.assertFalse(
            blocked.deliver(
                self.ctx(),
                TelegramReply(
                    files=[{"filename": "a.txt", "content": b"x"}]
                ),
            )
        )
        self.assertEqual(self.store.disabled, [("123", False)])

    def test_reply_normalization_and_empty(self):
        responder = TelegramReplyResponder(self.settings, client=self.client)
        self.assertFalse(responder.deliver(self.ctx(), None))
        self.assertTrue(responder.deliver(self.ctx(), "простой текст"))
        self.assertEqual(self.client.calls[-1][2], "простой текст")
        self.assertTrue(
            responder.deliver(self.ctx(), {"text": "из словаря"})
        )
        self.assertEqual(self.client.calls[-1][2], "из словаря")
        self.assertFalse(responder.deliver("not a ctx", TelegramReply(text="x")))
        self.assertFalse(
            responder.deliver(self.ctx(chat_id="", user_id=""), TelegramReply(text="x"))
        )


if __name__ == "__main__":
    unittest.main()
