import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from matrix_alice.integrations.http import HttpResponse
from matrix_alice.integrations.telegram.client import (
    TelegramClient,
    TelegramError,
    _encode_multipart,
)

MISSING = str(Path(tempfile.gettempdir()) / "matrix-alice-missing-telegram")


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
            return json_response({"ok": True, "result": True})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def make_client(responses=None, **kwargs):
    pool = FakePool(responses)
    sleeps = []
    client = TelegramClient(
        "123:secret-token",
        timeout=5,
        pool=pool,
        sleep=sleeps.append,
        **kwargs,
    )
    return client, pool, sleeps


def body_of(call):
    return json.loads(call[2]["body"].decode("utf-8"))


class TelegramClientErrorTests(unittest.TestCase):
    def test_error_properties(self):
        err = TelegramError(
            "x",
            status=429,
            error_code=429,
            description="Too Many Requests",
            retry_after=3.0,
        )
        self.assertTrue(err.is_rate_limit)
        self.assertEqual(err.retry_after, 3.0)
        self.assertTrue(
            TelegramError("x", description="Bad Request: bot was blocked by the user").is_bot_blocked
        )
        self.assertTrue(
            TelegramError("x", description="Bad Request: chat not found").is_chat_not_found
        )
        self.assertTrue(
            TelegramError("x", description="Bad Request: can't parse entities").is_parse_error
        )
        self.assertTrue(
            TelegramError("x", description="Bad Request: message is not modified").is_message_not_modified
        )
        self.assertTrue(
            TelegramError("x", description="Bad Request: query is too old").is_query_too_old
        )
        self.assertTrue(TelegramError("x", status=403).is_forbidden)
        self.assertTrue(TelegramError("x", status=409).is_conflict)

    def test_429_retry_after_sleeps_and_retries_once(self):
        client, pool, sleeps = make_client([
            json_response(
                {
                    "ok": False,
                    "error_code": 429,
                    "description": "Too Many Requests",
                    "parameters": {"retry_after": 2},
                },
                status=429,
            ),
            json_response({"ok": True, "result": {"message_id": 7}}),
        ])
        result = client.send_message("42", "hi")
        self.assertEqual(result, {"message_id": 7})
        self.assertEqual(sleeps, [2.0])
        self.assertEqual(len(pool.calls), 2)

    def test_429_retry_after_too_long_raises_without_sleep(self):
        client, pool, sleeps = make_client([
            json_response(
                {
                    "ok": False,
                    "error_code": 429,
                    "description": "Too Many Requests",
                    "parameters": {"retry_after": 10},
                },
                status=429,
            )
        ])
        with self.assertRaises(TelegramError) as ctx:
            client.send_message("42", "hi")
        self.assertTrue(ctx.exception.is_rate_limit)
        self.assertEqual(ctx.exception.retry_after, 10.0)
        self.assertEqual(sleeps, [])
        self.assertEqual(len(pool.calls), 1)

    def test_error_sanitizes_token_and_pool_exceptions(self):
        client, pool, _ = make_client([
            json_response(
                {
                    "ok": False,
                    "error_code": 400,
                    "description": "bad token 123:secret-token",
                },
                status=400,
            )
        ])
        with self.assertRaises(TelegramError) as ctx:
            client.get_me()
        self.assertNotIn("secret-token", str(ctx.exception))
        self.assertIn("***", str(ctx.exception))

        client2, pool2, _ = make_client([RuntimeError("boom 123:secret-token")])
        with self.assertRaises(TelegramError) as ctx2:
            client2.get_me()
        self.assertNotIn("secret-token", str(ctx2.exception))
        self.assertIn("***", str(ctx2.exception))

    def test_parse_error_falls_back_to_plain(self):
        client, pool, _ = make_client([
            json_response(
                {
                    "ok": False,
                    "error_code": 400,
                    "description": "Bad Request: can't parse entities",
                },
                status=400,
            ),
            json_response({"ok": True, "result": {"message_id": 1}}),
        ])
        result = client.send_message("42", "<b>broken", parse_mode="HTML")
        self.assertEqual(result["message_id"], 1)
        self.assertEqual(body_of(pool.calls[0])["parse_mode"], "HTML")
        second = body_of(pool.calls[1])
        self.assertNotIn("parse_mode", second)
        self.assertEqual(second["text"], "broken")

        client2, pool2, _ = make_client([
            json_response(
                {
                    "ok": False,
                    "error_code": 400,
                    "description": "Bad Request: can't parse entities",
                },
                status=400,
            ),
            json_response({"ok": True, "result": {"message_id": 2}}),
        ])
        client2.edit_message_text("42", 5, "<i>x", parse_mode="HTML")
        second = body_of(pool2.calls[1])
        self.assertEqual(second["message_id"], 5)
        self.assertNotIn("parse_mode", second)

    def test_unavailable_without_token(self):
        client = TelegramClient("")
        self.assertFalse(client.available)
        self.assertNotIn("token", repr(client))
        with self.assertRaises(TelegramError):
            client.get_me()


class TelegramClientMethodTests(unittest.TestCase):
    def test_edit_delete_action_and_rich(self):
        client, pool, _ = make_client([
            json_response({"ok": True, "result": {"message_id": 1}}),
            json_response({"ok": True, "result": True}),
            json_response({"ok": True, "result": True}),
            json_response({"ok": True, "result": True}),
            json_response({"ok": True, "result": {"message_id": 3}}),
            json_response({"ok": True, "result": True}),
        ])
        client.edit_message_text(
            "42", 1, "new", reply_markup={"inline_keyboard": []},
            parse_mode="HTML", disable_web_page_preview=True,
        )
        call = pool.calls[0]
        self.assertTrue(call[1].endswith("/editMessageText"))
        body = body_of(call)
        self.assertEqual(body["message_id"], 1)
        self.assertEqual(body["link_preview_options"], {"is_disabled": True})

        self.assertTrue(client.delete_message("42", 1))
        self.assertEqual(body_of(pool.calls[1]), {"chat_id": "42", "message_id": 1})
        self.assertTrue(client.send_chat_action("42", "typing", message_thread_id=9))
        body = body_of(pool.calls[2])
        self.assertEqual(body["message_thread_id"], 9)
        self.assertEqual(body["action"], "typing")
        client.edit_message_reply_markup("42", 2, reply_markup={"inline_keyboard": []})
        self.assertEqual(body_of(pool.calls[3])["message_id"], 2)
        client.send_rich_message("42", html="<b>x</b>", protect_content=True)
        body = body_of(pool.calls[4])
        self.assertEqual(body["rich_message"], {"html": "<b>x</b>"})
        self.assertTrue(body["protect_content"])
        with self.assertRaises(ValueError):
            client.send_rich_message("42")
        client.send_message_draft("42", 9, "draft", parse_mode="HTML")
        self.assertEqual(body_of(pool.calls[5])["draft_id"], 9)

    def test_send_message_options_and_thread(self):
        client, pool, _ = make_client([
            json_response({"ok": True, "result": {"message_id": 1}})
        ])
        client.send_message(
            "42", "hello", reply_markup={"inline_keyboard": []},
            parse_mode="HTML", disable_notification=True,
            message_thread_id=3, protect_content=True,
            reply_to_message_id=4,
        )
        body = body_of(pool.calls[0])
        self.assertEqual(body["message_thread_id"], 3)
        self.assertTrue(body["protect_content"])
        self.assertEqual(body["reply_parameters"], {"message_id": 4})
        self.assertTrue(body["disable_notification"])
        self.assertEqual(body["parse_mode"], "HTML")

    def test_files_and_voice_multipart(self):
        client, pool, _ = make_client([
            json_response({"ok": True, "result": {"file_id": "f1", "file_path": "voice/a.ogg"}}),
            HttpResponse(status=200, headers={}, body=b"\x01\x02audio"),
            json_response({"ok": True, "result": {"message_id": 2}}),
            json_response({"ok": True, "result": {"message_id": 3}}),
        ])
        info = client.get_file("f1")
        self.assertEqual(info["file_path"], "voice/a.ogg")
        self.assertEqual(body_of(pool.calls[0]), {"file_id": "f1"})
        data = client.download_file("voice/a.ogg", max_bytes=100)
        self.assertEqual(data, b"\x01\x02audio")
        self.assertEqual(pool.calls[1][0], "GET")
        self.assertIn("/file/bot123:secret-token/voice/a.ogg", pool.calls[1][1])

        client.send_document(
            "42", "report.md", b"# hi",
            caption="cap", parse_mode="HTML", mime_type="text/markdown",
            reply_markup={"inline_keyboard": []}, message_thread_id=4,
        )
        call = pool.calls[2]
        self.assertIn("multipart/form-data; boundary=", call[2]["headers"]["Content-Type"])
        self.assertIn(b'filename="report.md"', call[2]["body"])
        self.assertIn(b"# hi", call[2]["body"])
        self.assertIn(b'name="chat_id"', call[2]["body"])
        self.assertGreaterEqual(call[2]["timeout"], 60.0)

        client.send_voice(
            "42", "v.ogg", b"OggS", caption="voice",
            duration=3, disable_notification=True,
        )
        body = pool.calls[3][2]["body"]
        self.assertIn(b'name="duration"', body)
        self.assertIn(b"voice", body)
        self.assertIn(b"OggS", body)

        client2, pool2, _ = make_client([
            HttpResponse(status=200, headers={}, body=b"123456")
        ])
        with self.assertRaises(TelegramError):
            client2.download_file("x", max_bytes=3)

    def test_encode_multipart_escapes_quotes_and_booleans(self):
        body, content_type = _encode_multipart(
            {"flag": True, "obj": {"a": 1}, "skip": None},
            {"file": ('a"b.txt', b"data", "text/plain")},
        )
        self.assertTrue(content_type.startswith("multipart/form-data; boundary="))
        self.assertIn(b'filename="a_b.txt"', body)
        self.assertIn(b"true", body)
        self.assertIn(b'{"a":1}', body)
        self.assertNotIn(b"skip", body)


class TelegramClientMenuAndPollingTests(unittest.TestCase):
    def test_commands_menu_webhook_and_updates(self):
        client, pool, _ = make_client([
            json_response({"ok": True, "result": True}),
            json_response({"ok": True, "result": [{"command": "ping", "description": "pong"}]}),
            json_response({"ok": True, "result": True}),
            json_response({"ok": True, "result": {"type": "commands"}}),
            json_response({"ok": True, "result": {"url": ""}}),
            json_response({"ok": True, "result": True}),
            json_response({"ok": True, "result": [{"update_id": 1}]}),
            json_response({"ok": True, "result": [{}, {"update_id": 2}]}),
            json_response({"ok": True, "result": {"id": 123, "username": "bot"}}),
        ])
        self.assertTrue(client.set_my_commands(
            [("/start", "Start"), {"command": "help", "description": "Help"},
             {"command": "", "description": "skip"}, ("bad",)],
            scope={"type": "all_private_chats"}, language_code="ru",
        ))
        body = body_of(pool.calls[0])
        self.assertEqual(body["commands"], [
            {"command": "start", "description": "Start"},
            {"command": "help", "description": "Help"},
        ])
        self.assertEqual(body["scope"], {"type": "all_private_chats"})
        self.assertEqual(body["language_code"], "ru")
        self.assertEqual(client.get_my_commands(), [{"command": "ping", "description": "pong"}])
        self.assertEqual(body_of(pool.calls[1]), {})
        self.assertTrue(client.set_chat_menu_button(chat_id=42))
        self.assertEqual(body_of(pool.calls[2])["menu_button"], {"type": "commands"})
        self.assertEqual(client.get_chat_menu_button(chat_id=42), {"type": "commands"})
        self.assertEqual(client.get_webhook_info(), {"url": ""})
        self.assertTrue(client.delete_webhook(drop_pending_updates=True))
        self.assertEqual(body_of(pool.calls[5]), {"drop_pending_updates": True})

        # sendWidget was not called; next calls are getUpdates/getUpdates/getMe
        updates = client.get_updates(offset=5, timeout=1)
        self.assertEqual(updates, [{"update_id": 1}])
        body = body_of(pool.calls[6])
        self.assertEqual(body["offset"], 5)
        self.assertEqual(body["allowed_updates"], ["message", "callback_query"])
        self.assertEqual(pool.calls[6][2]["timeout"], 6.0)

        client.get_updates(allowed_updates=["message", "callback_query"])
        self.assertEqual(
            body_of(pool.calls[7])["allowed_updates"],
            ["message", "callback_query"],
        )
        self.assertEqual(client.get_me()["username"], "bot")
        self.assertEqual(body_of(pool.calls[8]), {})

    def test_answer_callback_query_and_delete_webhook_default(self):
        client, pool, _ = make_client([
            json_response({"ok": True, "result": True}),
            json_response({"ok": True, "result": True}),
        ])
        client.answer_callback_query(
            "cb1", "text", show_alert=True, url="https://x", cache_time=3
        )
        self.assertEqual(body_of(pool.calls[0]), {
            "callback_query_id": "cb1",
            "text": "text",
            "show_alert": True,
            "url": "https://x",
            "cache_time": 3,
        })
        self.assertTrue(client.delete_webhook())
        self.assertEqual(body_of(pool.calls[1]), {})


if __name__ == "__main__":
    unittest.main()
