import json
import unittest

from matrix_alice.core.telegram.formatting import (
    MAX_RICH_MESSAGE_LEN,
    downgrade_rich_html,
    has_markdown,
    markdown_to_plain,
    markdown_to_rich_html,
    markdown_to_telegram_html,
    validate_rich_html,
    validate_rich_markdown,
)
from matrix_alice.integrations.http import HttpResponse
from matrix_alice.integrations.telegram import client as client_module
from matrix_alice.integrations.telegram.client import TelegramClient, TelegramError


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
            return json_response({"ok": True, "result": {"message_id": 1}})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def make_client(responses=None):
    pool = FakePool(responses)
    client = TelegramClient(
        "123:secret-token",
        timeout=5,
        pool=pool,
        api_base="https://tg.test",
        sleep=lambda _: None,
    )
    return client, pool


def body_of(call):
    return json.loads(call[2]["body"].decode("utf-8"))


class RichFormattingTests(unittest.TestCase):
    def test_structured_markdown_rich_html_escaping_and_safety(self):
        source = (
            "# Заголовок\n\n"
            "**Жирный** и *курсив*, `код`, ~~зачёркнуто~~, ||спойлер||, "
            "[ссылка](https://example.com/?a=1&b=2), "
            "<script>alert(1)</script>.\n\n"
            "- один\n"
            "- два\n\n"
            "1. раз\n"
            "2. два\n\n"
            "- [x] сделано\n"
            "- [ ] нет\n\n"
            "```python\n"
            'print("<b>hi</b> & bye")\n'
            "```\n\n"
            "| Имя | Значение |\n"
            "| --- | --- |\n"
            "| A | **1** |\n\n"
            "> Цитата с `кодом`\n\n"
            "---\n"
        )
        rich = markdown_to_rich_html(source)
        self.assertIn("<h1>Заголовок</h1>", rich)
        self.assertIn("<b>Жирный</b>", rich)
        self.assertIn("<i>курсив</i>", rich)
        self.assertIn("<code>код</code>", rich)
        self.assertIn("<s>зачёркнуто</s>", rich)
        self.assertIn("<tg-spoiler>спойлер</tg-spoiler>", rich)
        self.assertIn(
            '<a href="https://example.com/?a=1&amp;b=2">ссылка</a>', rich
        )
        self.assertIn("<ul><li>один</li><li>два</li></ul>", rich)
        self.assertIn("<ol><li>раз</li><li>два</li></ol>", rich)
        self.assertIn(
            '<input type="checkbox" checked>сделано', rich
        )
        self.assertIn('<input type="checkbox">нет', rich)
        self.assertIn(
            '<pre><code class="language-python">'
            'print("&lt;b&gt;hi&lt;/b&gt; &amp; bye")</code></pre>',
            rich,
        )
        self.assertNotIn("<b>hi</b>", rich)
        self.assertIn("<table><tr><th>Имя</th><th>Значение</th></tr>", rich)
        self.assertIn("<td><b>1</b></td>", rich)
        self.assertIn(
            "<blockquote>Цитата с <code>кодом</code></blockquote>", rich
        )
        self.assertIn("<hr/>", rich)
        self.assertNotIn("<script>", rich)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rich)
        self.assertEqual(validate_rich_html(rich), rich)

        fallback = markdown_to_telegram_html(source)
        for forbidden in (
            "<h1",
            "<ul",
            "<ol",
            "<li",
            "<table",
            "<tr",
            "<td",
            "<input",
            "<hr",
            "<p>",
        ):
            self.assertNotIn(forbidden, fallback)
        self.assertIn("<b>Заголовок</b>", fallback)
        self.assertIn("• один", fallback)
        self.assertIn("1. раз", fallback)
        self.assertIn("☑ сделано", fallback)
        self.assertIn("☐ нет", fallback)
        self.assertIn(
            '<pre><code class="language-python">'
            'print("&lt;b&gt;hi&lt;/b&gt; &amp; bye")</code></pre>',
            fallback,
        )
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", fallback)
        self.assertIn("<b>Имя</b> | <b>Значение</b>", fallback)

    def test_inline_safety_links_and_plain_rendering(self):
        rich = markdown_to_rich_html(
            "**<script>alert(1)</script>** & <img src=x>\n\n"
            "[клик](javascript:alert(1)) и [ок](https://ok.example/x)\n\n"
            "![alt](https://evil.example/photo.png)"
        )
        self.assertNotIn("<script", rich)
        self.assertNotIn("<img", rich)
        self.assertNotIn('href="javascript', rich)
        self.assertIn("&lt;script&gt;", rich)
        self.assertIn("&amp;", rich)
        self.assertIn('<a href="https://ok.example/x">ок</a>', rich)
        self.assertNotIn("<img", rich)
        self.assertIn("&lt;img src=x&gt;", rich)
        self.assertIn("alt", rich)

        plain = markdown_to_plain(
            "**bold**\n\n- item\n\n[x](https://e.example)"
        )
        self.assertIn("bold", plain)
        self.assertNotIn("**", plain)
        self.assertIn("• item", plain)
        self.assertIn("x (https://e.example)", plain)

    def test_has_markdown_detection(self):
        self.assertFalse(has_markdown("простой текст"))
        self.assertFalse(has_markdown("2 * 3 = 6"))
        self.assertFalse(has_markdown("<b>raw</b>"))
        self.assertFalse(has_markdown(""))
        self.assertTrue(has_markdown("# Heading"))
        self.assertTrue(has_markdown("**bold**"))
        self.assertTrue(has_markdown("- item"))
        self.assertTrue(has_markdown("```\ncode\n```"))
        self.assertTrue(has_markdown("`code`"))
        self.assertTrue(has_markdown("[x](https://e.example)"))
        self.assertTrue(has_markdown("> quote"))
        self.assertTrue(has_markdown("| A | B |\n| --- | --- |\n| 1 | 2 |"))

    def test_validate_rich_html_limits_tags_attrs_and_balance(self):
        self.assertEqual(MAX_RICH_MESSAGE_LEN, 32768)
        self.assertEqual(client_module.MAX_RICH_MESSAGE_LEN, 32768)
        self.assertEqual(
            validate_rich_html("<b>ok</b><table><tr><td>1</td></tr></table>"),
            "<b>ok</b><table><tr><td>1</td></tr></table>",
        )
        bad_markup = [
            "<div>x</div>",
            "<script>alert(1)</script>",
            '<img src="https://evil.example/x.png">',
            '<video src="https://evil.example/x.mp4"></video>',
            '<tg-map lat="1" long="2" zoom="3"/>',
            '<tg-button type="url" url="https://x">x</tg-button>',
            '<tg-button-row><tg-button type="url" url="https://x">x</tg-button></tg-button-row>',
            '<a href="javascript:alert(1)">x</a>',
            '<a href="data:text/html,x">x</a>',
            '<b onclick="x">y</b>',
            '<b>unclosed',
            "text <b>stray</b> > bracket",
            "<b></i>",
            "a" * (MAX_RICH_MESSAGE_LEN + 1),
        ]
        for markup in bad_markup:
            with self.subTest(markup=markup[:40]):
                with self.assertRaises(ValueError):
                    validate_rich_html(markup)

    def test_downgrade_rich_html_never_leaks_unsupported_tags(self):
        source = (
            "# T\n\n"
            "- [x] yes\n"
            "- [ ] no\n\n"
            "| A | B |\n"
            "| --- | --- |\n"
            "| 1 | 2 |\n\n"
            "<script>evil</script>"
        )
        rich = markdown_to_rich_html(source)
        safe = downgrade_rich_html(rich)
        for forbidden in ("<h1", "<ul", "<li", "<table", "<input", "<script"):
            self.assertNotIn(forbidden, safe)
        self.assertIn("<b>T</b>", safe)
        self.assertIn("☑ yes", safe)
        self.assertIn("☐ no", safe)
        self.assertNotIn("• ☑", safe)
        self.assertIn("A | B", safe)
        self.assertIn("1 | 2", safe)
        self.assertIn("&lt;script&gt;evil&lt;/script&gt;", safe)

        explicit = (
            "<h1>Title</h1>"
            '<ul><li><a href="https://x.example/a?b=1&amp;c=2">link</a></li></ul>'
            '<a href="javascript:alert(1)">bad</a>'
            "<p>para <b>bold</b></p>"
            "<hr/>"
        )
        downgraded = downgrade_rich_html(explicit)
        for forbidden in ("<h1", "<ul", "<li", "<p>", "<hr"):
            self.assertNotIn(forbidden, downgraded)
        self.assertIn("<b>Title</b>", downgraded)
        self.assertIn(
            '<a href="https://x.example/a?b=1&amp;c=2">link</a>',
            downgraded,
        )
        self.assertNotIn("javascript:", downgraded)
        self.assertIn("bad", downgraded)
        self.assertIn("para <b>bold</b>", downgraded)

    def test_validate_rich_markdown_rejects_html_and_media(self):
        self.assertEqual(
            validate_rich_markdown("**bold** [x](https://e.example)"),
            "**bold** [x](https://e.example)",
        )
        for markup in (
            "<b>x</b>",
            "text <tg-spoiler>x</tg-spoiler>",
            "![alt](https://evil.example/photo.png)",
            "[x](javascript:alert(1))",
            "a" * (MAX_RICH_MESSAGE_LEN + 1),
            "",
        ):
            with self.subTest(markup=markup[:40]):
                with self.assertRaises(ValueError):
                    validate_rich_markdown(markup)


class RichClientTests(unittest.TestCase):
    def test_send_rich_message_html_payload_and_targeting(self):
        client, pool = make_client(
            [json_response({"ok": True, "result": {"message_id": 7}})]
        )
        markup = {
            "inline_keyboard": [
                [{"text": "OK", "callback_data": "ok"}]
            ]
        }
        result = client.send_rich_message(
            "777",
            html="<b>Привет</b>",
            reply_markup=markup,
            disable_notification=True,
            message_thread_id=3,
            protect_content=True,
            reply_to_message_id=4,
        )
        self.assertEqual(result, {"message_id": 7})
        method, url, kwargs = pool.calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(url, "https://tg.test/bot123:secret-token/sendRichMessage")
        body = json.loads(kwargs["body"].decode("utf-8"))
        self.assertEqual(
            body,
            {
                "chat_id": "777",
                "rich_message": {"html": "<b>Привет</b>"},
                "reply_markup": markup,
                "disable_notification": True,
                "message_thread_id": 3,
                "protect_content": True,
                "reply_parameters": {"message_id": 4},
            },
        )

    def test_send_rich_message_markdown_payload_and_validation(self):
        client, pool = make_client(
            [json_response({"ok": True, "result": {"message_id": 8}})]
        )
        result = client.send_rich_message("42", markdown="**hi**")
        self.assertEqual(result, {"message_id": 8})
        body = body_of(pool.calls[0])
        self.assertEqual(body, {"chat_id": "42", "rich_message": {"markdown": "**hi**"}})

        for kwargs in (
            {},
            {"html": "<b>x</b>", "markdown": "**x**"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    client.send_rich_message("42", **kwargs)
        with self.assertRaises(ValueError):
            client.send_rich_message("42", html="<div>x</div>")
        with self.assertRaises(ValueError):
            client.send_rich_message("42", html='<img src="https://x">')
        with self.assertRaises(ValueError):
            client.send_rich_message("42", html="<b>" + "a" * 32762 + "</b>")
        with self.assertRaises(ValueError):
            client.send_rich_message("42", markdown="<b>x</b>")
        with self.assertRaises(ValueError):
            client.send_rich_message(
                "42", markdown="![x](https://evil.example/x.png)"
            )
        self.assertEqual(len(pool.calls), 1)

    def test_send_rich_message_accepts_exact_rich_limit(self):
        html = "<b>" + "a" * (MAX_RICH_MESSAGE_LEN - 7) + "</b>"
        self.assertEqual(len(html), MAX_RICH_MESSAGE_LEN)
        client, pool = make_client(
            [json_response({"ok": True, "result": {"message_id": 9}})]
        )
        self.assertEqual(
            client.send_rich_message("42", html=html)["message_id"], 9
        )
        self.assertEqual(body_of(pool.calls[0])["rich_message"]["html"], html)

    def test_rich_errors_are_classified_from_transport_and_api_rejections(self):
        unsupported = TelegramError(
            "x",
            status=400,
            error_code=400,
            description="Bad Request: rich messages are not supported",
        )
        self.assertTrue(unsupported.is_rich_unsupported)
        self.assertFalse(unsupported.is_transport_error)

        parse_error = TelegramError(
            "x",
            status=400,
            error_code=400,
            description="Bad Request: can't parse rich message entities",
        )
        self.assertTrue(parse_error.is_rich_unsupported)

        too_long = TelegramError(
            "x",
            status=400,
            error_code=400,
            description="Bad Request: message is too long",
        )
        self.assertTrue(too_long.is_rich_unsupported)

        method_missing = TelegramError(
            "x", status=404, error_code=404, description="Not Found"
        )
        self.assertTrue(method_missing.is_rich_unsupported)

        chat_missing = TelegramError(
            "x",
            status=400,
            error_code=400,
            description="Bad Request: chat not found",
        )
        self.assertFalse(chat_missing.is_rich_unsupported)

        blocked = TelegramError(
            "x",
            status=403,
            error_code=403,
            description="Forbidden: bot was blocked by the user",
        )
        self.assertFalse(blocked.is_rich_unsupported)

        rate_limit = TelegramError(
            "x",
            status=429,
            error_code=429,
            description="Too Many Requests",
        )
        self.assertFalse(rate_limit.is_rich_unsupported)

        server_error = TelegramError(
            "x",
            status=502,
            error_code=502,
            description="Bad Gateway",
        )
        self.assertFalse(server_error.is_rich_unsupported)
        self.assertTrue(server_error.is_transport_error)

        transport = TelegramError(
            "Telegram sendRichMessage request failed: timed out"
        )
        self.assertTrue(transport.is_transport_error)
        self.assertFalse(transport.is_rich_unsupported)

    def test_send_rich_message_http_and_transport_errors(self):
        client, pool = make_client(
            [
                json_response(
                    {
                        "ok": False,
                        "error_code": 400,
                        "description": (
                            "Bad Request: rich messages are not supported "
                            "for 123:secret-token"
                        ),
                    },
                    status=400,
                )
            ]
        )
        with self.assertRaises(TelegramError) as ctx:
            client.send_rich_message("42", html="<b>x</b>")
        self.assertTrue(ctx.exception.is_rich_unsupported)
        self.assertNotIn("secret-token", str(ctx.exception))
        self.assertEqual(len(pool.calls), 1)

        client2, pool2 = make_client([RuntimeError("boom 123:secret-token")])
        with self.assertRaises(TelegramError) as ctx2:
            client2.send_rich_message("42", html="<b>x</b>")
        self.assertTrue(ctx2.exception.is_transport_error)
        self.assertFalse(ctx2.exception.is_rich_unsupported)
        self.assertNotIn("secret-token", str(ctx2.exception))
        self.assertEqual(len(pool2.calls), 1)

    def test_document_and_voice_keep_protect_content_and_thread(self):
        client, pool = make_client(
            [
                json_response({"ok": True, "result": {"message_id": 1}}),
                json_response({"ok": True, "result": {"message_id": 2}}),
            ]
        )
        client.send_document(
            "42",
            "a.txt",
            b"data",
            protect_content=True,
            message_thread_id=5,
        )
        doc_body = pool.calls[0][2]["body"]
        self.assertIn(b'name="protect_content"', doc_body)
        self.assertIn(b'name="message_thread_id"', doc_body)

        client.send_voice(
            "42",
            "v.ogg",
            b"OggS",
            protect_content=True,
            message_thread_id=5,
        )
        voice_body = pool.calls[1][2]["body"]
        self.assertIn(b'name="protect_content"', voice_body)
        self.assertIn(b'name="message_thread_id"', voice_body)


if __name__ == "__main__":
    unittest.main()
