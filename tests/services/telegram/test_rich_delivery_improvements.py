import re
import unittest

from matrix_alice.config import Settings
from matrix_alice.core.telegram.formatting import MAX_MESSAGE_LEN, MAX_RICH_MESSAGE_LEN
from matrix_alice.core.telegram.models import (
    TelegramAttachment,
    TelegramContext,
    TelegramReply,
)
from matrix_alice.integrations.telegram.client import TelegramError
from matrix_alice.services.telegram.responder import TelegramReplyResponder


class FakeClient:
    def __init__(self):
        self.calls = []
        self.rich_attempts = 0
        self.rich_successes = 0
        self.rich_error = None
        self.rich_failures = {}

    def _rich(self, chat_id, kwargs):
        self.rich_attempts += 1
        if self.rich_attempts in self.rich_failures:
            raise self.rich_failures[self.rich_attempts]
        if self.rich_error is not None:
            raise self.rich_error
        self.rich_successes += 1
        self.calls.append(("send_rich_message", chat_id, kwargs))
        return {"message_id": self.rich_successes}

    def send_rich_message(self, chat_id, **kwargs):
        return self._rich(chat_id, kwargs)

    def send_message(self, chat_id, text, **kwargs):
        self.calls.append(("send_message", chat_id, text, kwargs))
        return [{"message_id": len(self.calls)}]

    def send_text(self, chat_id, text, **kwargs):
        self.calls.append(("send_text", chat_id, text, kwargs))
        return [{"message_id": len(self.calls)}]

    def edit_message_text(self, chat_id, message_id, text, **kwargs):
        self.calls.append(("edit_message_text", chat_id, message_id, text, kwargs))
        return True

    def edit_message_reply_markup(self, chat_id, message_id, **kwargs):
        self.calls.append(("edit_message_reply_markup", chat_id, message_id, kwargs))
        return True

    def delete_message(self, chat_id, message_id):
        self.calls.append(("delete_message", chat_id, message_id))
        return True

    def answer_callback_query(self, callback_id, text=None, **kwargs):
        self.calls.append(("answer_callback_query", callback_id, text, kwargs))
        return True

    def answer_widget_query(self, query_id, data):
        self.calls.append(("answer_widget_query", query_id, data))
        return True

    def send_document(self, chat_id, filename, content, **kwargs):
        self.calls.append(("send_document", chat_id, filename, content, kwargs))
        return True

    def send_voice(self, chat_id, filename, content, **kwargs):
        self.calls.append(("send_voice", chat_id, filename, content, kwargs))
        return True


class LegacyClient:
    """Client without send_rich_message, like older/simple test doubles."""

    def __init__(self):
        self.calls = []

    def send_message(self, chat_id, text, **kwargs):
        self.calls.append(("send_message", chat_id, text, kwargs))
        return [{"message_id": len(self.calls)}]


class FakeStore:
    def __init__(self):
        self.disabled = []

    def set_notifications_enabled(self, chat_id, enabled):
        self.disabled.append((chat_id, enabled))


class RichDeliveryTests(unittest.TestCase):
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

    def responder(self, client=None):
        return TelegramReplyResponder(
            self.settings,
            client=client if client is not None else self.client,
            store=self.store,
        )

    def test_ordinary_markdown_reply_uses_rich_html_with_metadata(self):
        reply = TelegramReply(
            text=(
                "# Итог\n\n"
                "- **готово**\n"
                "- `код`\n\n"
                "<script>alert(1)</script>"
            ),
            buttons=[[("OK", "ok")]],
            disable_notification=True,
            protect_content=True,
        )
        self.assertTrue(self.responder().deliver(self.ctx(thread_id=77), reply))
        self.assertEqual(self.client.rich_attempts, 1)
        self.assertEqual(
            [call[0] for call in self.client.calls], ["send_rich_message"]
        )
        _, chat_id, kwargs = self.client.calls[-1]
        self.assertEqual(chat_id, "123")
        html = kwargs["html"]
        self.assertIn("<h1>Итог</h1>", html)
        self.assertIn("<ul><li><b>готово</b></li><li><code>код</code></li></ul>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertEqual(
            kwargs["reply_markup"],
            {"inline_keyboard": [[{"text": "OK", "callback_data": "ok"}]]},
        )
        self.assertTrue(kwargs["disable_notification"])
        self.assertTrue(kwargs["protect_content"])
        self.assertEqual(kwargs["reply_to_message_id"], 10)
        self.assertEqual(kwargs["message_thread_id"], 77)

    def test_plain_text_and_raw_html_stay_plain(self):
        self.assertTrue(
            self.responder().deliver(self.ctx(), TelegramReply(text="простой текст"))
        )
        self.assertEqual(self.client.rich_attempts, 0)
        name, _chat, text, kwargs = self.client.calls[-1]
        self.assertEqual((name, text), ("send_message", "простой текст"))
        self.assertIsNone(kwargs["parse_mode"])

        self.client.calls.clear()
        self.assertTrue(
            self.responder().deliver(
                self.ctx(), TelegramReply(text="<b>НЕ HTML</b>")
            )
        )
        self.assertEqual(self.client.rich_attempts, 0)
        name, _chat, text, kwargs = self.client.calls[-1]
        self.assertEqual((name, text), ("send_message", "<b>НЕ HTML</b>"))
        self.assertIsNone(kwargs["parse_mode"])

    def test_known_rich_rejections_fall_back_to_safe_standard_html(self):
        errors = [
            TelegramError(
                "x",
                status=400,
                error_code=400,
                description="Bad Request: rich messages are not supported",
            ),
            TelegramError("x", status=404, error_code=404, description="Not Found"),
            TelegramError(
                "x",
                status=400,
                error_code=400,
                description="Bad Request: can't parse entities",
            ),
        ]
        markup_text = (
            "## План\n\n"
            "- **шаг**\n"
            "- [x] готово\n\n"
            "| A | B |\n"
            "| --- | --- |\n"
            "| 1 | 2 |\n\n"
            "<script>x</script>"
        )
        for error in errors:
            with self.subTest(error=error.description):
                client = FakeClient()
                client.rich_error = error
                reply = TelegramReply(
                    text=markup_text,
                    buttons=[[("OK", "ok")]],
                    disable_notification=True,
                    protect_content=True,
                )
                ok = TelegramReplyResponder(
                    self.settings, client=client
                ).deliver(self.ctx(thread_id=77), reply)
                self.assertTrue(ok)
                self.assertEqual(client.rich_attempts, 1)
                self.assertEqual(
                    [call[0] for call in client.calls], ["send_message"]
                )
                _, chat_id, text, kwargs = client.calls[0]
                self.assertEqual(chat_id, "123")
                self.assertEqual(kwargs["parse_mode"], "HTML")
                for forbidden in (
                    "<h2",
                    "<ul",
                    "<li",
                    "<table",
                    "<input",
                    "<p>",
                    "<hr",
                ):
                    self.assertNotIn(forbidden, text)
                self.assertIn("<b>План</b>", text)
                self.assertIn("• <b>шаг</b>", text)
                self.assertIn("☑ готово", text)
                self.assertIn("<b>A</b> | <b>B</b>", text)
                self.assertIn("&lt;script&gt;x&lt;/script&gt;", text)
                self.assertNotIn("<script>", text)
                self.assertEqual(
                    kwargs["reply_markup"],
                    {"inline_keyboard": [[{"text": "OK", "callback_data": "ok"}]]},
                )
                self.assertTrue(kwargs["disable_notification"])
                self.assertTrue(kwargs["protect_content"])
                self.assertEqual(kwargs["reply_to_message_id"], 10)
                self.assertEqual(kwargs["message_thread_id"], 77)

    def test_rich_format_validation_error_falls_back_to_standard_html(self):
        self.client.rich_error = ValueError("rich html is invalid")
        reply = TelegramReply(text="# T\n\n- **x**")
        self.assertTrue(self.responder().deliver(self.ctx(), reply))
        self.assertEqual(self.client.rich_attempts, 1)
        self.assertEqual(self.client.calls[0][0], "send_message")
        text = self.client.calls[0][2]
        self.assertIn("<b>T</b>", text)
        self.assertIn("• <b>x</b>", text)
        self.assertNotIn("<h1", text)

    def test_rich_transport_error_is_never_resent_as_html(self):
        self.client.rich_error = TelegramError(
            "Telegram sendRichMessage request failed: timed out"
        )
        reply = TelegramReply(text="# T\n\n- **x**")
        self.assertFalse(self.responder().deliver(self.ctx(), reply))
        self.assertEqual(self.client.rich_attempts, 1)
        self.assertEqual(self.client.calls, [])

        # A separate attachment is not the same message, so it may still go out.
        attachment_client = FakeClient()
        attachment_client.rich_error = TelegramError(
            "Telegram sendRichMessage request failed: timed out"
        )
        reply_with_file = TelegramReply(
            text="# T\n\n- **x**",
            files=[TelegramAttachment(filename="a.txt", content=b"x")],
        )
        self.assertTrue(
            TelegramReplyResponder(self.settings, client=attachment_client).deliver(
                self.ctx(), reply_with_file
            )
        )
        self.assertEqual(attachment_client.rich_attempts, 1)
        self.assertEqual(
            [call[0] for call in attachment_client.calls], ["send_document"]
        )

    def test_rich_http_rejection_does_not_disable_other_delivery(self):
        self.client.rich_error = TelegramError(
            "x",
            status=400,
            error_code=400,
            description="Bad Request: rich message is too long",
        )
        reply = TelegramReply(text="# T")
        self.assertTrue(self.responder().deliver(self.ctx(), reply))
        self.assertEqual(self.client.calls[0][0], "send_message")
        self.assertEqual(self.client.calls[0][3]["parse_mode"], "HTML")

    def test_long_markdown_uses_valid_rich_chunks_with_unicode(self):
        part = "**Привет** " + "абвгд " * 20 + "\n\n"
        source = part * 300 + "КОНЕЦ-МАРКЕР"
        self.assertGreater(len(source), MAX_RICH_MESSAGE_LEN)
        reply = TelegramReply(
            text=source,
            buttons=[[("OK", "ok")]],
            disable_notification=True,
            protect_content=True,
        )
        self.assertTrue(self.responder().deliver(self.ctx(thread_id=77), reply))
        self.assertGreaterEqual(self.client.rich_attempts, 2)
        self.assertTrue(
            all(call[0] == "send_rich_message" for call in self.client.calls)
        )
        all_html = []
        for index, call in enumerate(self.client.calls):
            kwargs = call[2]
            html = kwargs["html"]
            self.assertLessEqual(len(html), MAX_RICH_MESSAGE_LEN)
            all_html.append(html)
            self.assertTrue(kwargs["disable_notification"])
            self.assertTrue(kwargs["protect_content"])
            self.assertEqual(kwargs["message_thread_id"], 77)
            if index == len(self.client.calls) - 1:
                self.assertIsNotNone(kwargs["reply_markup"])
            else:
                self.assertIsNone(kwargs["reply_markup"])
            if index == 0:
                self.assertEqual(kwargs["reply_to_message_id"], 10)
            else:
                self.assertNotIn("reply_to_message_id", kwargs)
        from matrix_alice.core.telegram.formatting import validate_rich_html

        for html in all_html:
            validate_rich_html(html)
        self.assertEqual("".join(all_html).count("абвгд"), 300 * 20)
        self.assertIn("КОНЕЦ-МАРКЕР", all_html[-1])

    def test_long_markdown_fallback_chunks_respect_standard_limit(self):
        self.client.rich_error = TelegramError(
            "x",
            status=400,
            error_code=400,
            description="Bad Request: rich messages are not supported",
        )
        source = ("**Жирный** " + "ю" * 500 + "\n\n") * 12 + "ФИНАЛ-МАРКЕР"
        reply = TelegramReply(
            text=source,
            buttons=[[("OK", "ok")]],
            disable_notification=True,
            protect_content=True,
        )
        self.assertTrue(self.responder().deliver(self.ctx(thread_id=77), reply))
        self.assertEqual(self.client.rich_attempts, 1)
        sends = [call for call in self.client.calls if call[0] == "send_message"]
        self.assertGreater(len(sends), 1)
        texts = []
        for index, call in enumerate(sends):
            _name, _chat, text, kwargs = call
            texts.append(text)
            self.assertLessEqual(len(text), MAX_MESSAGE_LEN)
            self.assertEqual(kwargs["parse_mode"], "HTML")
            self.assertTrue(kwargs["disable_notification"])
            self.assertTrue(kwargs["protect_content"])
            self.assertEqual(kwargs["message_thread_id"], 77)
            if index == len(sends) - 1:
                self.assertIsNotNone(kwargs["reply_markup"])
            else:
                self.assertIsNone(kwargs["reply_markup"])
            if index == 0:
                self.assertEqual(kwargs["reply_to_message_id"], 10)
            else:
                self.assertIsNone(kwargs["reply_to_message_id"])
            self.assertNotIn("<h1", text)
            self.assertNotIn("<ul", text)
        self.assertEqual("".join(texts).count("ю"), 12 * 500)
        self.assertIn("ФИНАЛ-МАРКЕР", texts[-1])

    def test_partial_rich_failure_falls_back_only_for_remaining_chunks(self):
        part = "**блок** " + "данные " * 20 + "\n\n"
        source = "НАЧАЛО-ПЕРВОГО\n\n" + part * 300 + "КОНЕЦ-ПОСЛЕДНЕГО"
        self.client.rich_failures = {
            2: TelegramError(
                "x",
                status=400,
                error_code=400,
                description="Bad Request: rich message is too long",
            )
        }
        reply = TelegramReply(
            text=source,
            buttons=[[("OK", "ok")]],
            disable_notification=True,
            protect_content=True,
        )
        self.assertTrue(self.responder().deliver(self.ctx(thread_id=77), reply))
        self.assertEqual(self.client.rich_attempts, 2)
        rich_calls = [c for c in self.client.calls if c[0] == "send_rich_message"]
        send_calls = [c for c in self.client.calls if c[0] == "send_message"]
        self.assertEqual(len(rich_calls), 1)
        self.assertIn("НАЧАЛО-ПЕРВОГО", rich_calls[0][2]["html"])
        self.assertTrue(send_calls)
        self.assertIsNotNone(send_calls[-1][3]["reply_markup"])
        fallback_texts = [call[2] for call in send_calls]
        self.assertNotIn("НАЧАЛО-ПЕРВОГО", "".join(fallback_texts))
        self.assertIn("КОНЕЦ-ПОСЛЕДНЕГО", fallback_texts[-1])
        for call in send_calls:
            kwargs = call[3]
            self.assertEqual(kwargs["parse_mode"], "HTML")
            self.assertIsNone(kwargs["reply_to_message_id"])
            self.assertEqual(kwargs["message_thread_id"], 77)
            for forbidden in ("<h1", "<h2", "<p>", "<ul", "<ol", "<li", "<table", "<input"):
                self.assertNotIn(forbidden, call[2])

    def test_callback_edit_uses_standard_html_and_never_rich(self):
        ctx = self.ctx(
            kind="callback",
            callback_id="cb1",
            message_id=55,
            thread_id=5,
        )
        reply = TelegramReply(
            text="## Итог\n\n- **готово**\n- `код`",
            edit_text=True,
            buttons=[[("OK", "ok")]],
        )
        self.assertTrue(self.responder().deliver(ctx, reply))
        self.assertEqual(self.client.rich_attempts, 0)
        names = [call[0] for call in self.client.calls]
        self.assertEqual(names[0], "answer_callback_query")
        self.assertEqual(names[1], "edit_message_text")
        self.assertNotIn("send_rich_message", names)
        _, chat_id, message_id, text, kwargs = self.client.calls[1]
        self.assertEqual((chat_id, message_id), ("123", 55))
        self.assertEqual(kwargs["parse_mode"], "HTML")
        self.assertIn("<b>Итог</b>", text)
        self.assertIn("• <b>готово</b>", text)
        self.assertIn("<code>код</code>", text)
        for forbidden in ("<h2", "<ul", "<li", "<p>"):
            self.assertNotIn(forbidden, text)

    def test_explicit_rich_html_valid_attachments_and_targeting(self):
        attachment = TelegramAttachment(
            filename="report.txt", content=b"data", mime_type="text/plain"
        )
        reply = TelegramReply(
            rich_html="<h1>Заголовок</h1><ul><li><b>пункт</b></li></ul>",
            buttons=[[("OK", "ok")]],
            disable_notification=True,
            protect_content=True,
            reply_to_message_id=99,
            files=[attachment],
        )
        self.assertTrue(self.responder().deliver(self.ctx(thread_id=77), reply))
        self.assertEqual(
            [call[0] for call in self.client.calls],
            ["send_rich_message", "send_document"],
        )
        _, _chat, rich_kwargs = self.client.calls[0]
        self.assertEqual(
            rich_kwargs["html"],
            "<h1>Заголовок</h1><ul><li><b>пункт</b></li></ul>",
        )
        self.assertEqual(
            rich_kwargs["reply_markup"],
            {"inline_keyboard": [[{"text": "OK", "callback_data": "ok"}]]},
        )
        self.assertTrue(rich_kwargs["disable_notification"])
        self.assertTrue(rich_kwargs["protect_content"])
        self.assertEqual(rich_kwargs["reply_to_message_id"], 99)
        self.assertEqual(rich_kwargs["message_thread_id"], 77)
        _, _chat, filename, _content, doc_kwargs = self.client.calls[1]
        self.assertEqual(filename, "report.txt")
        self.assertIsNone(doc_kwargs["reply_markup"])
        self.assertTrue(doc_kwargs["protect_content"])
        self.assertEqual(doc_kwargs["message_thread_id"], 77)

    def test_invalid_explicit_rich_html_downgrades_without_rich_attempt(self):
        reply = TelegramReply(
            rich_html=(
                "<div>плохо</div>"
                "<h1>ok</h1>"
                '<img src="https://evil.example/x.png">'
                '<tg-button type="url" url="https://x">btn</tg-button>'
            ),
            buttons=[[("OK", "ok")]],
            disable_notification=True,
            protect_content=True,
        )
        self.assertTrue(self.responder().deliver(self.ctx(thread_id=77), reply))
        self.assertEqual(self.client.rich_attempts, 0)
        self.assertEqual(self.client.calls[0][0], "send_message")
        _, _chat, text, kwargs = self.client.calls[0]
        self.assertEqual(kwargs["parse_mode"], "HTML")
        self.assertIn("плохо", text)
        self.assertIn("<b>ok</b>", text)
        self.assertIn("btn", text)
        self.assertIn("&lt;div&gt;", text)
        for forbidden in (
            "<div",
            "<h1",
            "<img",
            "<tg-button",
            "evil.example",
        ):
            self.assertNotIn(forbidden, text)
        self.assertEqual(
            kwargs["reply_markup"],
            {"inline_keyboard": [[{"text": "OK", "callback_data": "ok"}]]},
        )
        self.assertTrue(kwargs["disable_notification"])
        self.assertTrue(kwargs["protect_content"])

    def test_explicit_rich_api_rejection_downgrades_rich_html(self):
        self.client.rich_error = TelegramError(
            "x",
            status=400,
            error_code=400,
            description="Bad Request: rich message parse error",
        )
        reply = TelegramReply(
            rich_html="<h1>Заголовок</h1><p>Текст <b>ок</b></p>",
            buttons=[[("OK", "ok")]],
            disable_notification=True,
            protect_content=True,
        )
        self.assertTrue(self.responder().deliver(self.ctx(thread_id=77), reply))
        self.assertEqual(self.client.rich_attempts, 1)
        self.assertEqual(self.client.calls[0][0], "send_message")
        _, _chat, text, kwargs = self.client.calls[0]
        self.assertEqual(kwargs["parse_mode"], "HTML")
        self.assertIn("<b>Заголовок</b>", text)
        self.assertIn("Текст <b>ок</b>", text)
        for forbidden in ("<h1", "<p>"):
            self.assertNotIn(forbidden, text)
        self.assertIsNotNone(kwargs["reply_markup"])
        self.assertTrue(kwargs["disable_notification"])
        self.assertTrue(kwargs["protect_content"])

    def test_rich_blocked_error_disables_notifications_without_fallback(self):
        self.client.rich_error = TelegramError(
            "x",
            status=403,
            error_code=403,
            description="Forbidden: bot was blocked by the user",
        )
        reply = TelegramReply(text="# T\n\n- x")
        self.assertFalse(self.responder().deliver(self.ctx(), reply))
        self.assertEqual(self.client.rich_attempts, 1)
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.store.disabled, [("123", False)])

    def test_client_without_rich_support_uses_safe_standard_html(self):
        legacy = LegacyClient()
        reply = TelegramReply(
            text="# T\n\n- **x**",
            buttons=[[("OK", "ok")]],
            disable_notification=True,
            protect_content=True,
        )
        self.assertTrue(
            TelegramReplyResponder(self.settings, client=legacy).deliver(
                self.ctx(thread_id=77), reply
            )
        )
        self.assertEqual(len(legacy.calls), 1)
        name, chat_id, text, kwargs = legacy.calls[0]
        self.assertEqual((name, chat_id), ("send_message", "123"))
        self.assertEqual(kwargs["parse_mode"], "HTML")
        self.assertIn("<b>T</b>", text)
        self.assertIn("• <b>x</b>", text)
        self.assertNotIn("<h1", text)
        self.assertNotIn("<ul", text)
        self.assertTrue(kwargs["disable_notification"])
        self.assertTrue(kwargs["protect_content"])
        self.assertEqual(kwargs["reply_to_message_id"], 10)
        self.assertEqual(kwargs["message_thread_id"], 77)

    def test_voice_caption_behavior_is_preserved(self):
        reply = TelegramReply(
            text="# Не заголовок, а подпись",
            voice=TelegramAttachment(
                filename="reply.ogg",
                content=b"OggS",
                mime_type="audio/ogg",
                duration=3,
            ),
            protect_content=True,
        )
        self.assertTrue(self.responder().deliver(self.ctx(thread_id=77), reply))
        self.assertEqual(self.client.rich_attempts, 0)
        self.assertEqual(self.client.calls[0][0], "send_voice")
        kwargs = self.client.calls[0][4]
        self.assertEqual(kwargs["caption"], "Не заголовок, а подпись")
        self.assertTrue(kwargs["protect_content"])
        self.assertEqual(kwargs["message_thread_id"], 77)


if __name__ == "__main__":
    unittest.main()
