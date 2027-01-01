import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from matrix_alice.config import Settings
from matrix_alice.integrations.http import HttpResponse
from matrix_alice.integrations.telegram import (
    API_BASE,
    MAX_MESSAGE_LEN,
    TelegramClient,
    TelegramError,
    inline_keyboard,
    read_telegram_chat_id,
    read_telegram_token,
    split_message,
)
from matrix_alice.services.telegram import (
    CommandTelegramSender,
    TelegramBridge,
    TelegramChannel,
)

MISSING = str(Path(tempfile.gettempdir()) / "matrix-alice-missing-telegram")


def make_settings(**overrides):
    base = dict(
        telegram_bot_token_path=MISSING + "-token",
        telegram_chat_id_path=MISSING + "-chat",
        telegram_bot_token="",
        telegram_chat_id="",
        telegram_send_command="",
        telegram_bridge_enabled=False,
        telegram_poll_timeout=0,
        telegram_allowed_chat_ids="",
    )
    base.update(overrides)
    return Settings(**base)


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
            return json_response({"ok": True, "result": {}})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class FakeTelegramClient:
    def __init__(self, updates=None, send_error=None, available=True):
        self.available = available
        self.updates = list(updates or [])
        self.send_error = send_error
        self.sent = []
        self.send_attempts = 0
        self.get_updates_calls = []
        self.callback_answers = []

    def send_text(
        self,
        chat_id,
        text,
        *,
        reply_markup=None,
        parse_mode=None,
        disable_notification=False,
    ):
        self.send_attempts += 1
        if self.send_error is not None:
            raise self.send_error
        self.sent.append(
            {
                "chat_id": chat_id,
                "text": text,
                "reply_markup": reply_markup,
                "parse_mode": parse_mode,
                "disable_notification": disable_notification,
            }
        )
        return [{"message_id": len(self.sent)}]

    def get_updates(self, offset=None, timeout=25, allowed_updates=None):
        self.get_updates_calls.append(
            {
                "offset": offset,
                "timeout": timeout,
                "allowed_updates": allowed_updates,
            }
        )
        updates, self.updates = self.updates, []
        return updates

    def answer_callback_query(self, callback_query_id, text=None):
        self.callback_answers.append((callback_query_id, text))
        return {"ok": True, "result": True}


class RecordingSender:
    def __init__(self, result=True):
        self.result = result
        self.calls = []

    def __call__(self, text):
        self.calls.append(text)
        return self.result


class TelegramHelperTests(unittest.TestCase):
    def test_read_token_env_and_file_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "token"
            path.write_text(" file-token \n", encoding="utf-8")
            self.assertEqual(read_telegram_token(str(path)), "file-token")
            self.assertEqual(
                read_telegram_token(str(path), " env-token "), "env-token"
            )
            self.assertEqual(
                read_telegram_token(str(Path(tmp) / "missing")), ""
            )
            self.assertEqual(
                read_telegram_token(str(Path(tmp) / "missing"), "   "), ""
            )

    def test_read_chat_id_env_and_file_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat"
            path.write_text(" 123456\n", encoding="utf-8")
            self.assertEqual(read_telegram_chat_id(str(path)), "123456")
            self.assertEqual(
                read_telegram_chat_id(str(path), " 999 "), "999"
            )
            self.assertEqual(
                read_telegram_chat_id(str(Path(tmp) / "missing")), ""
            )

    def test_inline_keyboard(self):
        markup = inline_keyboard(
            [
                [("Да", "confirm"), ("Нет", "decline")],
                [],
                [("Пусто", "")],
            ]
        )
        self.assertEqual(
            markup,
            {
                "inline_keyboard": [
                    [
                        {"text": "Да", "callback_data": "confirm"},
                        {"text": "Нет", "callback_data": "decline"},
                    ],
                    [{"text": "Пусто", "callback_data": ""}],
                ]
            },
        )
        self.assertEqual(inline_keyboard([]), {"inline_keyboard": []})
        self.assertEqual(inline_keyboard(None), {"inline_keyboard": []})

    def test_split_message_boundaries(self):
        self.assertEqual(split_message(""), [])
        self.assertEqual(split_message("   \n "), [])
        self.assertEqual(split_message(" привет "), ["привет"])
        self.assertEqual(split_message("коротко"), ["коротко"])

        self.assertEqual(
            split_message("a" * 10, limit=4), ["aaaa", "aaaa", "aa"]
        )
        chunks = split_message("один два три", limit=8)
        self.assertEqual(chunks, ["один", "два три"])
        self.assertTrue(all(len(chunk) <= 8 for chunk in chunks))

        chunks = split_message("первая\nвторая\nтретья", limit=15)
        self.assertEqual(chunks, ["первая\nвторая", "третья"])

        long_text = "x" * 9000
        chunks = split_message(long_text)
        self.assertEqual(len(chunks), 3)
        self.assertTrue(
            all(len(chunk) <= MAX_MESSAGE_LEN for chunk in chunks)
        )
        self.assertEqual("".join(chunks), long_text)


class TelegramClientTests(unittest.TestCase):
    def test_send_message_request_shape(self):
        pool = FakePool(
            [json_response({"ok": True, "result": {"message_id": 42}})]
        )
        client = TelegramClient(
            " 123:SECRET ", pool=pool, api_base="https://tg.test/"
        )
        self.assertTrue(client.available)
        markup = inline_keyboard([[("Да", "confirm")]])
        result = client.send_message(
            777,
            "Привет",
            reply_markup=markup,
            parse_mode="HTML",
            disable_notification=True,
        )
        self.assertEqual(result, {"message_id": 42})
        method, url, kwargs = pool.calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(url, "https://tg.test/bot123:SECRET/sendMessage")
        self.assertEqual(kwargs["headers"]["Content-Type"], "application/json")
        self.assertEqual(kwargs["headers"]["User-Agent"], "matrix-alice/1.0")
        self.assertEqual(kwargs["timeout"], 10.0)
        body = json.loads(kwargs["body"].decode("utf-8"))
        self.assertEqual(
            body,
            {
                "chat_id": 777,
                "text": "Привет",
                "parse_mode": "HTML",
                "reply_markup": markup,
                "disable_notification": True,
            },
        )

    def test_send_message_omits_unset_optional_fields(self):
        pool = FakePool(
            [json_response({"ok": True, "result": {"message_id": 1}})]
        )
        client = TelegramClient("TOKEN", timeout=3.5, pool=pool)
        client.send_message("chat", "hi")
        _, _, kwargs = pool.calls[0]
        body = json.loads(kwargs["body"].decode("utf-8"))
        self.assertEqual(body, {"chat_id": "chat", "text": "hi"})
        self.assertEqual(kwargs["timeout"], 3.5)

    def test_unavailable_without_token(self):
        pool = FakePool()
        client = TelegramClient("   ", pool=pool)
        self.assertFalse(client.available)
        with self.assertRaises(TelegramError):
            client.send_message(1, "x")
        self.assertEqual(pool.calls, [])

    def test_default_pool_and_api_base(self):
        client = TelegramClient("TOKEN", timeout=4.0)
        self.assertEqual(API_BASE, "https://api.telegram.org")
        self.assertEqual(client.api_base, API_BASE)
        self.assertEqual(client.pool.default_timeout, 4.0)

    def test_send_text_splits_and_attaches_markup_to_first_chunk(self):
        pool = FakePool(
            [
                json_response({"ok": True, "result": {"message_id": 1}}),
                json_response({"ok": True, "result": {"message_id": 2}}),
            ]
        )
        client = TelegramClient("TOKEN", pool=pool)
        markup = inline_keyboard([[("Да", "confirm")]])
        text = "a" * 5000
        results = client.send_text(
            555,
            text,
            reply_markup=markup,
            parse_mode="HTML",
            disable_notification=True,
        )
        self.assertEqual(
            results, [{"message_id": 1}, {"message_id": 2}]
        )
        self.assertEqual(len(pool.calls), 2)
        bodies = [
            json.loads(call[2]["body"].decode("utf-8")) for call in pool.calls
        ]
        self.assertEqual(bodies[0]["text"], "a" * MAX_MESSAGE_LEN)
        self.assertEqual(bodies[1]["text"], "a" * 904)
        self.assertEqual(bodies[0]["reply_markup"], markup)
        self.assertNotIn("reply_markup", bodies[1])
        for call, body in zip(pool.calls, bodies):
            self.assertTrue(call[1].endswith("/sendMessage"))
            self.assertEqual(body["chat_id"], 555)
            self.assertEqual(body["parse_mode"], "HTML")
            self.assertTrue(body["disable_notification"])

    def test_send_text_empty_does_not_call_pool(self):
        pool = FakePool()
        client = TelegramClient("TOKEN", pool=pool)
        self.assertEqual(client.send_text(1, "   "), [])
        self.assertEqual(pool.calls, [])

    def test_get_updates_body_and_result(self):
        pool = FakePool(
            [
                json_response(
                    {"ok": True, "result": [{"update_id": 5}]}
                ),
                json_response({"ok": True, "result": {"not": "a list"}}),
            ]
        )
        client = TelegramClient("TOKEN", pool=pool)
        updates = client.get_updates(
            offset=4, timeout=7, allowed_updates=["message"]
        )
        self.assertEqual(updates, [{"update_id": 5}])
        method, url, kwargs = pool.calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(url, "https://api.telegram.org/botTOKEN/getUpdates")
        self.assertEqual(kwargs["timeout"], 12.0)
        body = json.loads(kwargs["body"].decode("utf-8"))
        self.assertEqual(
            body,
            {
                "timeout": 7,
                "allowed_updates": ["message"],
                "offset": 4,
            },
        )

        self.assertEqual(client.get_updates(offset=None, timeout=0), [])
        body = json.loads(pool.calls[1][2]["body"].decode("utf-8"))
        self.assertEqual(
            body,
            {
                "timeout": 0,
                "allowed_updates": ["message", "callback_query"],
            },
        )
        self.assertEqual(pool.calls[1][2]["timeout"], 5.0)

    def test_answer_callback_query_and_get_me(self):
        pool = FakePool(
            [
                json_response({"ok": True, "result": True}),
                json_response({"ok": True, "result": True}),
                json_response({"ok": True, "result": {"id": 1}}),
            ]
        )
        client = TelegramClient("TOKEN", pool=pool)
        client.answer_callback_query("cb1", text="ок")
        client.answer_callback_query("cb2")
        self.assertEqual(client.get_me(), {"id": 1})
        first = json.loads(pool.calls[0][2]["body"].decode("utf-8"))
        self.assertEqual(first, {"callback_query_id": "cb1", "text": "ок"})
        self.assertTrue(
            pool.calls[0][1].endswith("/answerCallbackQuery")
        )
        second = json.loads(pool.calls[1][2]["body"].decode("utf-8"))
        self.assertEqual(second, {"callback_query_id": "cb2"})
        self.assertTrue(pool.calls[2][1].endswith("/getMe"))

    def test_http_error_and_ok_false_raise_without_token_leak(self):
        token = "123:SECRET"
        pool = FakePool(
            [
                json_response(
                    {"ok": False, "description": "Unauthorized"},
                    status=401,
                ),
                json_response(
                    {"ok": False, "description": "Bad Request"},
                    status=200,
                ),
                HttpResponse(502, {}, b"Bad Gateway"),
                ValueError(
                    f"unsupported URL: https://tg.test/bot{token}/getMe"
                ),
            ]
        )
        client = TelegramClient(
            token, pool=pool, api_base="https://tg.test"
        )
        self.assertNotIn(token, repr(client))

        with self.assertRaises(TelegramError) as ctx:
            client.send_message(1, "x")
        message = str(ctx.exception)
        self.assertIn("Unauthorized", message)
        self.assertIn("401", message)
        self.assertNotIn(token, message)

        with self.assertRaises(TelegramError) as ctx:
            client.get_me()
        message = str(ctx.exception)
        self.assertIn("Bad Request", message)
        self.assertNotIn(token, message)

        with self.assertRaises(TelegramError) as ctx:
            client.get_me()
        message = str(ctx.exception)
        self.assertIn("Bad Gateway", message)
        self.assertIn("502", message)
        self.assertNotIn(token, message)

        with self.assertRaises(TelegramError) as ctx:
            client.get_me()
        message = str(ctx.exception)
        self.assertNotIn(token, message)
        self.assertIn("***", message)


class CommandTelegramSenderTests(unittest.TestCase):
    def test_empty_command_or_text_returns_false(self):
        self.assertFalse(CommandTelegramSender("")("привет"))
        self.assertFalse(CommandTelegramSender("send-helper")("   "))

    def test_success_and_failure(self):
        sender = CommandTelegramSender(
            "sudo -n -u matrix /usr/local/bin/matrix-telegram-send"
        )
        ok = SimpleNamespace(returncode=0, stderr=b"")
        with patch(
            "matrix_alice.services.telegram.service.subprocess.run",
            return_value=ok,
        ) as run:
            self.assertTrue(sender("Привет мир"))
        argv = run.call_args[0][0]
        self.assertEqual(
            argv,
            [
                "sudo",
                "-n",
                "-u",
                "matrix",
                "/usr/local/bin/matrix-telegram-send",
                "Привет мир",
            ],
        )
        self.assertTrue(run.call_args[1]["capture_output"])
        self.assertEqual(run.call_args[1]["timeout"], 15)

        bad = SimpleNamespace(returncode=1, stderr=b"boom")
        with patch(
            "matrix_alice.services.telegram.service.subprocess.run",
            return_value=bad,
        ):
            self.assertFalse(sender("Привет"))

        with patch(
            "matrix_alice.services.telegram.service.subprocess.run",
            side_effect=OSError("missing"),
        ):
            self.assertFalse(sender("Привет"))


class TelegramChannelTests(unittest.TestCase):
    def test_readers_receive_settings_values(self):
        seen = []

        def token_reader(path, env_value=""):
            seen.append(("token", path, env_value))
            return " tok "

        def chat_reader(path, env_value=""):
            seen.append(("chat", path, env_value))
            return " 555 "

        settings = make_settings(
            telegram_bot_token_path="/p/token",
            telegram_bot_token="env-token",
            telegram_chat_id_path="/p/chat",
            telegram_chat_id="777",
        )
        channel = TelegramChannel(
            settings,
            token_reader=token_reader,
            chat_reader=chat_reader,
            fallback_sender=RecordingSender(),
        )
        self.assertEqual(channel.token, "tok")
        self.assertEqual(channel.default_chat_id, "555")
        self.assertTrue(channel.bot_configured)
        self.assertTrue(channel.available)
        self.assertIn(("token", "/p/token", "env-token"), seen)
        self.assertIn(("chat", "/p/chat", "777"), seen)

    def test_send_with_client_routes_tg_and_default_chat(self):
        fake = FakeTelegramClient()
        settings = make_settings(
            telegram_bot_token="123:ABC",
            telegram_chat_id="999",
        )
        channel = TelegramChannel(settings, client=fake)
        self.assertTrue(channel.available)
        self.assertTrue(channel.bot_configured)
        self.assertEqual(channel.default_chat_id, "999")

        self.assertTrue(channel.send("tg:42", "Привет"))
        self.assertEqual(fake.sent[-1]["chat_id"], "42")
        self.assertEqual(fake.sent[-1]["text"], "Привет")

        buttons = [[("Да", "confirm"), ("Нет", "decline")]]
        self.assertTrue(
            channel.send(
                "default",
                "Всем",
                buttons=buttons,
                disable_notification=True,
                parse_mode="HTML",
            )
        )
        sent = fake.sent[-1]
        self.assertEqual(sent["chat_id"], "999")
        self.assertEqual(
            sent["reply_markup"],
            {
                "inline_keyboard": [
                    [
                        {"text": "Да", "callback_data": "confirm"},
                        {"text": "Нет", "callback_data": "decline"},
                    ]
                ]
            },
        )
        self.assertTrue(sent["disable_notification"])
        self.assertEqual(sent["parse_mode"], "HTML")

        markup = {"inline_keyboard": [[{"text": "x", "callback_data": "y"}]]}
        self.assertTrue(channel.send("tg:42", "кнопка", buttons=markup))
        self.assertEqual(fake.sent[-1]["reply_markup"], markup)

        self.assertTrue(channel.send_default("ещё"))
        self.assertEqual(fake.sent[-1]["chat_id"], "999")
        self.assertTrue(channel.notify("tg:7", "привет"))
        self.assertEqual(fake.sent[-1]["chat_id"], "7")

        count = len(fake.sent)
        self.assertFalse(channel.send("tg:42", "   "))
        self.assertEqual(len(fake.sent), count)

    def test_fallback_sender_when_no_token(self):
        recorder = RecordingSender(True)
        channel = TelegramChannel(make_settings(), fallback_sender=recorder)
        self.assertTrue(channel.available)
        self.assertFalse(channel.bot_configured)
        self.assertIsNone(channel.client)
        self.assertEqual(channel.default_chat_id, "")

        self.assertTrue(channel.send("default", "привет"))
        self.assertTrue(channel.send("tg:5", "тут"))
        self.assertEqual(recorder.calls, ["привет", "тут"])
        self.assertFalse(channel.send("default", "  "))

        failing = TelegramChannel(
            make_settings(), fallback_sender=RecordingSender(False)
        )
        self.assertFalse(failing.send("default", "не уйдёт"))

    def test_no_client_no_fallback_is_unavailable(self):
        channel = TelegramChannel(make_settings())
        self.assertFalse(channel.available)
        self.assertFalse(channel.bot_configured)
        self.assertFalse(channel.send("default", "привет"))

    def test_client_error_does_not_duplicate_via_fallback(self):
        fake = FakeTelegramClient(send_error=RuntimeError("boom"))
        recorder = RecordingSender(True)
        settings = make_settings(
            telegram_bot_token="tok", telegram_chat_id="999"
        )
        channel = TelegramChannel(
            settings, client=fake, fallback_sender=recorder
        )
        self.assertFalse(channel.send("tg:123", "раз"))
        self.assertFalse(channel.send("default", "два"))
        self.assertEqual(fake.send_attempts, 2)
        self.assertEqual(recorder.calls, [])

    def test_fallback_used_when_client_has_no_chat(self):
        fake = FakeTelegramClient()
        recorder = RecordingSender(True)
        settings = make_settings(telegram_bot_token="tok")
        channel = TelegramChannel(
            settings, client=fake, fallback_sender=recorder
        )
        self.assertTrue(channel.send("default", "без чата"))
        self.assertEqual(fake.send_attempts, 0)
        self.assertEqual(recorder.calls, ["без чата"])


class TelegramBridgeTests(unittest.TestCase):
    def test_poll_once_message_reply_buttons_and_offset(self):
        fake = FakeTelegramClient(
            updates=[
                {
                    "update_id": 10,
                    "message": {"chat": {"id": 123}, "text": "Привет"},
                }
            ]
        )
        channel = TelegramChannel(
            make_settings(
                telegram_bot_token="tok", telegram_chat_id="999"
            ),
            client=fake,
        )
        calls = []

        def on_message(user_id, text):
            calls.append((user_id, text))
            return {
                "text": "Ответ",
                "buttons": [[("Да", "confirm"), ("Нет", "decline")]],
                "disable_notification": True,
            }

        bridge = TelegramBridge(
            make_settings(
                telegram_bridge_enabled=True, telegram_poll_timeout=0
            ),
            channel,
            on_message,
        )
        self.assertTrue(bridge.enabled)
        self.assertIsNone(bridge.offset)
        self.assertEqual(bridge.poll_once(timeout=0), 1)
        self.assertEqual(calls, [("tg:123", "Привет")])
        self.assertEqual(bridge.offset, 11)
        self.assertEqual(
            fake.get_updates_calls,
            [{"offset": None, "timeout": 0, "allowed_updates": None}],
        )
        self.assertEqual(len(fake.sent), 1)
        sent = fake.sent[0]
        self.assertEqual(sent["chat_id"], "123")
        self.assertEqual(sent["text"], "Ответ")
        self.assertEqual(
            sent["reply_markup"],
            {
                "inline_keyboard": [
                    [
                        {"text": "Да", "callback_data": "confirm"},
                        {"text": "Нет", "callback_data": "decline"},
                    ]
                ]
            },
        )
        self.assertTrue(sent["disable_notification"])

        self.assertEqual(bridge.poll_once(timeout=0), 0)
        self.assertEqual(fake.get_updates_calls[-1]["offset"], 11)

    def test_poll_once_callback_queries_map_to_text(self):
        fake = FakeTelegramClient(
            updates=[
                {
                    "update_id": 20,
                    "callback_query": {
                        "id": "cb1",
                        "data": "confirm",
                        "message": {"chat": {"id": 321}},
                    },
                },
                {
                    "update_id": 21,
                    "callback_query": {
                        "id": "cb2",
                        "data": "decline",
                        "message": {"chat": {"id": 321}},
                    },
                },
                {
                    "update_id": 22,
                    "callback_query": {
                        "id": "cb3",
                        "data": "свой текст",
                        "message": {"chat": {"id": 321}},
                    },
                },
            ]
        )
        channel = TelegramChannel(
            make_settings(
                telegram_bot_token="tok", telegram_chat_id="999"
            ),
            client=fake,
        )
        calls = []

        def on_message(user_id, text):
            calls.append((user_id, text))
            return "Ответ: " + text

        bridge = TelegramBridge(
            make_settings(
                telegram_bridge_enabled=True, telegram_poll_timeout=0
            ),
            channel,
            on_message,
        )
        self.assertEqual(bridge.poll_once(timeout=0), 3)
        self.assertEqual(
            calls,
            [
                ("tg:321", "подтверждаю"),
                ("tg:321", "нет"),
                ("tg:321", "свой текст"),
            ],
        )
        self.assertEqual(
            fake.callback_answers,
            [("cb1", None), ("cb2", None), ("cb3", None)],
        )
        self.assertEqual(
            [sent["text"] for sent in fake.sent],
            [
                "Ответ: подтверждаю",
                "Ответ: нет",
                "Ответ: свой текст",
            ],
        )
        self.assertTrue(all(sent["chat_id"] == "321" for sent in fake.sent))
        self.assertEqual(bridge.offset, 23)

    def test_allowed_chat_filtering_still_answers_callbacks(self):
        settings = make_settings(
            telegram_bridge_enabled=True,
            telegram_poll_timeout=0,
            telegram_allowed_chat_ids=" 123, 456 ,",
        )
        fake = FakeTelegramClient(
            updates=[
                {
                    "update_id": 30,
                    "message": {"chat": {"id": 999}, "text": "чужой"},
                },
                {
                    "update_id": 31,
                    "callback_query": {
                        "id": "cbx",
                        "data": "confirm",
                        "message": {"chat": {"id": 999}},
                    },
                },
                {
                    "update_id": 32,
                    "message": {"chat": {"id": 123}, "text": "свой"},
                },
            ]
        )
        channel = TelegramChannel(
            make_settings(
                telegram_bot_token="tok", telegram_chat_id="999"
            ),
            client=fake,
        )
        calls = []
        bridge = TelegramBridge(
            settings,
            channel,
            lambda user_id, text: (
                calls.append((user_id, text)) or "Ответ"
            ),
        )
        self.assertEqual(bridge.poll_once(timeout=0), 1)
        self.assertEqual(calls, [("tg:123", "свой")])
        self.assertEqual(fake.callback_answers, [("cbx", None)])
        self.assertEqual(len(fake.sent), 1)
        self.assertEqual(fake.sent[0]["chat_id"], "123")
        self.assertEqual(bridge.offset, 33)

    def test_callback_errors_and_empty_replies_do_not_crash(self):
        fake = FakeTelegramClient(
            updates=[
                {
                    "update_id": 40,
                    "message": {"chat": {"id": 5}, "text": "упади"},
                },
                {
                    "update_id": 41,
                    "message": {"chat": {"id": 5}, "text": "пусто"},
                },
            ]
        )
        channel = TelegramChannel(
            make_settings(
                telegram_bot_token="tok", telegram_chat_id="999"
            ),
            client=fake,
        )

        def on_message(user_id, text):
            if text == "упади":
                raise RuntimeError("boom")
            return {"text": "   "}

        bridge = TelegramBridge(
            make_settings(
                telegram_bridge_enabled=True, telegram_poll_timeout=0
            ),
            channel,
            on_message,
        )
        self.assertEqual(bridge.poll_once(timeout=0), 2)
        self.assertEqual(fake.sent, [])
        self.assertEqual(bridge.offset, 42)

    def test_disabled_bridge_start_creates_no_thread(self):
        fake = FakeTelegramClient()
        channel = TelegramChannel(
            make_settings(
                telegram_bot_token="tok", telegram_chat_id="999"
            ),
            client=fake,
        )
        bridge = TelegramBridge(
            make_settings(telegram_bridge_enabled=False),
            channel,
            lambda user_id, text: "x",
        )
        self.assertFalse(bridge.enabled)
        self.assertFalse(bridge.start())
        self.assertIsNone(bridge._thread)
        bridge.run_forever()
        self.assertEqual(fake.get_updates_calls, [])

        unavailable = FakeTelegramClient(available=False)
        channel2 = TelegramChannel(
            make_settings(telegram_bot_token="tok"), client=unavailable
        )
        bridge2 = TelegramBridge(
            make_settings(telegram_bridge_enabled=True),
            channel2,
            lambda user_id, text: "x",
        )
        self.assertFalse(bridge2.enabled)
        self.assertFalse(bridge2.start())
        self.assertIsNone(bridge2._thread)

    def test_bridge_uses_direct_client_when_channel_is_none(self):
        fake = FakeTelegramClient(
            updates=[
                {
                    "update_id": 50,
                    "message": {"chat": {"id": 77}, "text": "Привет"},
                }
            ]
        )
        bridge = TelegramBridge(
            make_settings(
                telegram_bridge_enabled=True, telegram_poll_timeout=0
            ),
            None,
            lambda user_id, text: "Ответ",
            client=fake,
        )
        self.assertTrue(bridge.enabled)
        self.assertEqual(bridge.poll_once(timeout=0), 1)
        self.assertEqual(
            fake.sent,
            [
                {
                    "chat_id": "77",
                    "text": "Ответ",
                    "reply_markup": None,
                    "parse_mode": None,
                    "disable_notification": False,
                }
            ],
        )
        self.assertEqual(bridge.offset, 51)


if __name__ == "__main__":
    unittest.main()
