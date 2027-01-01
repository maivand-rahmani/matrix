import unittest

from matrix_alice.core.telegram import (
    COMMAND_CATALOG,
    MAX_MESSAGE_LEN,
    TelegramContext,
    TelegramReply,
    bot_commands,
    button,
    callback_button,
    clip,
    copy_text_button,
    escape_html,
    find_spec,
    format_agent_model,
    format_bytes,
    format_clock,
    format_direct_model,
    format_duration,
    format_uptime,
    help_text,
    html_bold,
    html_code,
    html_pre,
    html_quote,
    html_table,
    humanize_age,
    inline_keyboard,
    is_valid_callback_data,
    make_static,
    normalize_surface,
    parse_agent_model_ref,
    parse_callback_data,
    parse_command,
    parse_direct_model_ref,
    progress_bar,
    resolution_chain,
    resolve_alias,
    split_html,
    split_message,
    strip_html,
    surface_for_transport,
    url_button,
    validate_setting_value,
    webapp_button,
)
from matrix_alice.core.telegram.callbacks import MAX_BUTTON_TEXT, reply_keyboard


class CommandCatalogTests(unittest.TestCase):
    def test_parse_command_and_arguments(self):
        cmd = parse_command("/model set opencode-go/foo/high")
        self.assertIsNotNone(cmd)
        self.assertEqual(cmd.name, "model")
        self.assertEqual(cmd.args, ("set", "opencode-go/foo/high"))
        self.assertEqual(cmd.raw_args, "set opencode-go/foo/high")
        self.assertEqual(cmd.subject, "set")
        self.assertEqual(cmd.arg(5, "default"), "default")

    def test_parse_command_target_bot(self):
        cmd = parse_command("/help@MatrixBot", bot_username="@matrixbot")
        self.assertIsNotNone(cmd)
        self.assertEqual(cmd.name, "help")
        self.assertTrue(cmd.is_for_bot("matrixbot"))
        self.assertIsNone(parse_command("/help@OtherBot", bot_username="matrixbot"))
        self.assertIsNone(parse_command("plain text"))
        self.assertIsNone(parse_command("/"))
        self.assertIsNone(parse_command("/bad/name"))

    def test_aliases_and_specs(self):
        self.assertEqual(resolve_alias("/помощь"), "help")
        self.assertEqual(resolve_alias("статус"), "статус")
        spec = find_spec("/status@matrixbot")
        self.assertIsNotNone(spec)
        self.assertEqual(spec.name, "status")
        self.assertEqual(find_spec("/unknown"), None)
        names = [spec.name for spec in COMMAND_CATALOG]
        self.assertEqual(len(names), len(set(names)))
        for name in ("agent", "model", "status", "sessions", "compact", "reset",
                     "remind", "notes", "tasks", "logs", "disk", "uptime",
                     "notify", "help", "menu", "music"):
            self.assertIn(name, names)

    def test_bot_commands_and_help_text(self):
        russian = bot_commands()
        english = bot_commands("en")
        names = [item["command"] for item in russian]
        self.assertEqual(names, ["start", "help", "new", "cancel"])
        self.assertEqual(names, [item["command"] for item in english])
        self.assertNotIn("logs", names)
        for item in russian + english:
            self.assertTrue(3 <= len(item["description"]) <= 256)
        for name in names:
            self.assertIsNotNone(find_spec(name))
        text = help_text(admin=False)
        self.assertIn("<b>Команды Matrix Alice</b>", text)
        for name in names:
            self.assertIn("/" + name, text)
        self.assertNotIn("/agent", text)
        everything = help_text("all", admin=False)
        self.assertIn("/agent", everything)
        self.assertNotIn("/logs", everything)
        self.assertIn("/logs", help_text("all", admin=True))
        english_text = help_text(language="en")
        self.assertIn("What I can do", english_text)
        self.assertIn("All commands: /help all", english_text)
        specific = help_text("model", admin=True)
        self.assertIn("Использование:", specific)
        self.assertIn("/model", specific)
        self.assertIn("не найдена", help_text("no-such-command"))


class CallbackTests(unittest.TestCase):
    def test_callback_data_limits_and_parsing(self):
        self.assertTrue(is_valid_callback_data("x"))
        self.assertTrue(is_valid_callback_data("a" * 64))
        self.assertFalse(is_valid_callback_data("a" * 65))
        self.assertTrue(is_valid_callback_data("я" * 32))
        self.assertFalse(is_valid_callback_data("я" * 33))
        self.assertFalse(is_valid_callback_data(""))
        self.assertFalse(is_valid_callback_data("a\x00b"))
        self.assertEqual(make_static("cmd", "model", "set"), "cmd:model:set")
        self.assertEqual(make_static("a:b", "c"), "a_b:c")
        with self.assertRaises(ValueError):
            make_static("x" * 30, "y" * 40)
        self.assertEqual(parse_callback_data("confirm")["kind"], "legacy")
        self.assertEqual(parse_callback_data("decline")["kind"], "legacy")
        act = parse_callback_data("act:abc123")
        self.assertEqual(act["kind"], "action")
        self.assertEqual(act["token"], "abc123")
        self.assertEqual(parse_callback_data("act:")["kind"], "invalid")
        static = parse_callback_data("widget:status")
        self.assertEqual(static["kind"], "static")
        self.assertEqual(static["prefix"], "widget")
        self.assertEqual(parse_callback_data("")["kind"], "invalid")

    def test_keyboards_and_buttons(self):
        markup = inline_keyboard([
            [("One", "a:1"), button("Two", "b:2")],
            [],
            [{"text": "URL", "url": "https://example.org"}],
            [(None, None)],
        ])
        self.assertEqual(len(markup["inline_keyboard"]), 2)
        self.assertEqual(markup["inline_keyboard"][0][0]["callback_data"], "a:1")
        self.assertEqual(markup["inline_keyboard"][1][0]["url"], "https://example.org")
        data = "a" * 100
        with self.assertRaises(ValueError):
            callback_button("bad", data)
        btn = callback_button("label" * 30, "ok")
        self.assertLessEqual(len(btn["text"]), MAX_BUTTON_TEXT)
        self.assertIn("url", url_button("site", "https://example.org"))
        self.assertIn("web_app", webapp_button("app", "https://example.org/app"))
        self.assertEqual(copy_text_button("copy", "text")["copy_text"]["text"], "text")
        self.assertEqual(
            reply_keyboard([["A", ""], ["B"]])["keyboard"],
            [[{"text": "A"}], [{"text": "B"}]],
        )


class FormattingTests(unittest.TestCase):
    def test_escape_and_html_helpers(self):
        self.assertEqual(escape_html("<a&b>"), "&lt;a&amp;b&gt;")
        self.assertEqual(html_bold("x"), "<b>x</b>")
        self.assertEqual(html_code("a<b"), "<code>a&lt;b</code>")
        self.assertEqual(html_pre("x"), "<pre>x</pre>")
        self.assertEqual(html_quote("q"), "<blockquote>q</blockquote>")
        table = html_table(["H"], [["<v>"]])
        self.assertIn("<th>H</th>", table)
        self.assertIn("<td>&lt;v&gt;</td>", table)
        self.assertEqual(strip_html("<b>a &amp; b</b>"), "a & b")

    def test_clip_and_split_message(self):
        self.assertEqual(clip("  hello   world  ", 20), "hello world")
        self.assertEqual(clip("abcdefgh", 5), "abcd…")
        self.assertEqual(clip("abc", 1), "a")
        self.assertEqual(clip("abc", 0), "")
        self.assertEqual(split_message("", 100), [])
        chunks = split_message("word " * 100, 60)
        self.assertTrue(chunks)
        self.assertTrue(all(len(c) <= 60 for c in chunks))
        joined = " ".join(chunks)
        self.assertIn("word", joined)
        long_single = split_message("x" * 25, 10)
        self.assertEqual([len(c) for c in long_single], [10, 10, 5])

    def test_split_html_balances_tags_and_limits(self):
        html = "<b>" + ("word " * 80) + "</b>"
        chunks = split_html(html, 100)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 100)
            self.assertEqual(chunk.count("<b>"), chunk.count("</b>"))
        plain = split_html("<i>a</i>" * 50, 40)
        self.assertTrue(all(len(c) <= 40 for c in plain))
        self.assertEqual(split_html("", 100), [])
        self.assertEqual(split_html("short", 100), ["short"])

    def test_compact_formatters(self):
        self.assertEqual(format_duration(0), "0с")
        self.assertEqual(format_duration(59), "59с")
        self.assertEqual(format_duration(60), "1м")
        self.assertEqual(format_duration(3660), "1ч 1м")
        self.assertEqual(format_duration(90000), "1д 1ч")
        self.assertEqual(format_uptime(90), "1 мин")
        self.assertEqual(format_uptime(3660), "1 ч 1 мин")
        self.assertEqual(format_uptime("bad"), "н/д")
        self.assertEqual(format_bytes(512), "512 Б")
        self.assertEqual(format_bytes(2048), "2.0 КБ")
        self.assertEqual(format_bytes("bad"), "н/д")
        self.assertEqual(progress_bar(50, 10), "█████░░░░░")
        self.assertEqual(progress_bar(150, 4), "████")
        self.assertEqual(progress_bar("bad", 4), "░░░░")
        self.assertEqual(format_clock(0, "UTC"), "00:00")
        self.assertEqual(humanize_age(1000, now=1030), "только что")
        self.assertEqual(humanize_age(1000, now=1300), "5м")
        self.assertEqual(humanize_age(0), "")


class SettingsCoreTests(unittest.TestCase):
    def test_surfaces_and_model_refs(self):
        self.assertEqual(normalize_surface("telegram"), "telegram_text")
        self.assertEqual(normalize_surface("voice"), "telegram_voice")
        self.assertEqual(normalize_surface("yandex"), "yandex_voice")
        with self.assertRaises(ValueError):
            normalize_surface("nope")
        self.assertEqual(surface_for_transport("telegram"), "telegram_text")
        self.assertEqual(surface_for_transport("telegram", True), "telegram_voice")
        self.assertEqual(surface_for_transport("yandex"), "yandex_voice")

        model = parse_agent_model_ref("opencode-go/deepseek-v4/high")
        self.assertEqual((model.provider, model.model, model.variant),
                         ("opencode-go", "deepseek-v4", "high"))
        self.assertEqual(format_agent_model(model), "opencode-go/deepseek-v4/high")
        with self.assertRaises(ValueError):
            parse_agent_model_ref("")
        with self.assertRaises(ValueError):
            parse_agent_model_ref("no-slash")
        with self.assertRaises(ValueError):
            parse_agent_model_ref("a/b/c/d")
        with self.assertRaises(ValueError):
            parse_agent_model_ref("bad provider/model")

        direct = parse_direct_model_ref("deepseek/high")
        self.assertEqual(direct.key, "deepseek/high")
        self.assertEqual(format_direct_model(direct), "deepseek/high")
        self.assertEqual(parse_direct_model_ref("deepseek").key, "deepseek")
        with self.assertRaises(ValueError):
            parse_direct_model_ref("a/b/c")
        with self.assertRaises(ValueError):
            parse_direct_model_ref("/")

    def test_validate_setting_value(self):
        self.assertEqual(validate_setting_value("agent", "build"), "build")
        self.assertEqual(
            validate_setting_value("agent_model", "p/m/high"), "p/m/high"
        )
        self.assertEqual(validate_setting_value("direct_model", "m/low"), "m/low")
        self.assertEqual(validate_setting_value("response_style", "SHORT"), "short")
        self.assertEqual(validate_setting_value("notify", "on"), "1")
        self.assertEqual(validate_setting_value("notify", "off"), "0")
        self.assertEqual(validate_setting_value("voice_replies", "auto"), "auto")
        for key, value in (
            ("agent", "bad id"),
            ("agent_model", "bad"),
            ("direct_model", "a/b/c"),
            ("response_style", "loud"),
            ("notify", "maybe"),
            ("voice_replies", "loud"),
            ("unknown", "x"),
        ):
            with self.assertRaises(ValueError):
                validate_setting_value(key, value)

    def test_resolution_chain_order_and_inheritance(self):
        chain = resolution_chain("telegram_text", chat_id="42", user_id="7")
        self.assertEqual(
            chain,
            [
                ("chat", "42", "telegram_text"),
                ("channel", "telegram_text", "telegram_text"),
                ("user", "7", "telegram_text"),
            ],
        )
        voice_chain = resolution_chain(
            "telegram_voice", chat_id="42", user_id="7"
        )
        self.assertEqual(
            voice_chain,
            [
                ("chat", "42", "telegram_voice"),
                ("channel", "telegram_voice", "telegram_voice"),
                ("channel", "telegram_text", "telegram_text"),
                ("user", "7", "telegram_voice"),
                ("user", "7", "telegram_text"),
            ],
        )
        self.assertEqual(
            resolution_chain("yandex_voice")[0],
            ("channel", "yandex_voice", "yandex_voice"),
        )


class ModelTests(unittest.TestCase):
    def test_context_keys_and_reply_dict(self):
        ctx = TelegramContext(chat_id="100", chat_type="private", user_id="200")
        self.assertEqual(ctx.chat_key, "tg:100")
        self.assertEqual(ctx.user_key, "tg:200")
        self.assertTrue(ctx.is_private)
        group = TelegramContext(chat_id="-100", chat_type="supergroup")
        self.assertFalse(group.is_private)
        self.assertEqual(group.user_key, "tg:-100")
        reply = TelegramReply(
            text="hi",
            parse_mode="HTML",
            buttons=[["x"]],
            edit_message_id=5,
            delete_message_id=6,
            disable_notification=True,
        )
        data = reply.to_dict()
        self.assertEqual(data["text"], "hi")
        self.assertEqual(data["parse_mode"], "HTML")
        self.assertNotIn("reply_markup", data)
        reply.reply_markup = {"inline_keyboard": []}
        self.assertIn("reply_markup", reply.to_dict())


if __name__ == "__main__":
    unittest.main()
