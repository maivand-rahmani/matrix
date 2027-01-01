import unittest

from matrix_alice.config import Settings
from matrix_alice.core.telegram.models import TelegramContext, TelegramReply
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.integrations.storage.telegram_store import TelegramStore
from matrix_alice.services.telegram.responder import TelegramReplyResponder
from matrix_alice.services.telegram.service import (
    STRUCTURED_ALLOWED_UPDATES,
    TelegramBridge,
    parse_update,
)


class ParseUpdateTests(unittest.TestCase):
    def test_parse_message_update(self):
        update = {
            "update_id": 7,
            "message": {
                "message_id": 11,
                "message_thread_id": 3,
                "chat": {
                    "id": 123,
                    "type": "group",
                    "title": "Chat",
                    "username": "chat_u",
                },
                "from": {
                    "id": 456,
                    "username": "alice",
                    "first_name": "Alice",
                    "last_name": "Smith",
                },
                "caption": "подпись",
                "voice": {"file_id": "v1", "duration": 2},
                "photo": [{"file_id": "p1", "file_size": 10}],
                "document": {"file_id": "d1", "file_name": "a.txt"},
                "reply_to_message": {"message_id": 9, "from": {"is_bot": True}},
            },
        }
        ctx = parse_update(update)
        self.assertIsInstance(ctx, TelegramContext)
        self.assertEqual(ctx.kind, "message")
        self.assertEqual(ctx.update_id, 7)
        self.assertEqual(ctx.chat_id, "123")
        self.assertEqual(ctx.chat_type, "group")
        self.assertEqual(ctx.chat_title, "Chat")
        self.assertEqual(ctx.chat_username, "chat_u")
        self.assertEqual(ctx.user_id, "456")
        self.assertEqual(ctx.username, "alice")
        self.assertEqual(ctx.sender_name, "Alice Smith")
        self.assertEqual(ctx.message_id, 11)
        self.assertEqual(ctx.thread_id, 3)
        self.assertEqual(ctx.text, "")
        self.assertEqual(ctx.caption, "подпись")
        self.assertEqual(ctx.voice["file_id"], "v1")
        self.assertEqual(ctx.photo[0]["file_id"], "p1")
        self.assertEqual(ctx.document["file_id"], "d1")
        self.assertTrue(ctx.reply_to_message["from"]["is_bot"])
        self.assertEqual(ctx.raw_update, update)
        self.assertEqual(ctx.user_key, "tg:456")
        self.assertFalse(ctx.is_private)

    def test_parse_message_text_and_fallbacks(self):
        ctx = parse_update(
            {
                "message": {
                    "chat": {"id": -100, "type": "private"},
                    "text": "привет",
                }
            }
        )
        self.assertEqual(ctx.chat_id, "-100")
        self.assertEqual(ctx.user_id, "-100")
        self.assertEqual(ctx.text, "привет")
        self.assertIsNone(ctx.update_id)
        self.assertIsNone(parse_update({"message": {"chat": {}}}))
        self.assertIsNone(parse_update("bad"))
        self.assertIsNone(parse_update({"edited_message": {}}))

    def test_parse_callback_update(self):
        update = {
            "update_id": 8,
            "callback_query": {
                "id": "cb1",
                "data": "menu",
                "from": {"id": 10, "first_name": "Bob"},
                "message": {
                    "message_id": 20,
                    "chat": {"id": 10, "type": "private"},
                },
            },
        }
        ctx = parse_update(update)
        self.assertEqual(ctx.kind, "callback")
        self.assertEqual(ctx.callback_id, "cb1")
        self.assertEqual(ctx.callback_data, "menu")
        self.assertEqual(ctx.message_id, 20)
        self.assertEqual(ctx.chat_id, "10")
        self.assertEqual(ctx.chat_type, "private")

        no_message = parse_update(
            {"callback_query": {"id": "cb2", "data": "confirm", "from": {"id": 55}}}
        )
        self.assertEqual(no_message.kind, "callback")
        self.assertEqual(no_message.chat_id, "55")
        self.assertEqual(no_message.chat_type, "private")
        self.assertIsNone(parse_update({"callback_query": {"id": "x"}}))

class StructuredClient:
    def __init__(self, updates=None):
        self.available = True
        self.updates = list(updates or [])
        self.get_updates_calls = []
        self.answers = []
        self.sent = []

    def get_updates(self, offset=None, timeout=25, allowed_updates=None):
        self.get_updates_calls.append(
            {
                "offset": offset,
                "timeout": timeout,
                "allowed_updates": allowed_updates,
            }
        )
        result, self.updates = self.updates, []
        return result

    def answer_callback_query(self, callback_id, text=None, show_alert=False):
        self.answers.append((callback_id, text, show_alert))
        return True

    def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text, kwargs))
        return [{"message_id": len(self.sent)}]


def callback_update(update_id, data="menu", cb_id="cb1"):
    return {
        "update_id": update_id,
        "callback_query": {
            "id": cb_id,
            "data": data,
            "from": {"id": 42},
            "message": {"message_id": 6, "chat": {"id": 42}},
        },
    }


def text_update(update_id, text="Привет"):
    return {
        "update_id": update_id,
        "message": {
            "message_id": 7,
            "chat": {"id": 42, "type": "private"},
            "from": {"id": 42},
            "text": text,
        },
    }


class StructuredBridgeTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.addCleanup(self.db.close)
        self.store = TelegramStore(self.db)
        self.settings = Settings(
            telegram_bridge_enabled=True,
            telegram_poll_timeout=0,
        )

    def bridge(self, client, on_update):
        responder = TelegramReplyResponder(
            self.settings, client=client, store=self.store
        )
        return TelegramBridge(
            self.settings,
            None,
            on_update=on_update,
            client=client,
            responder=responder,
            dedupe_store=self.store,
        )

    def test_poll_processes_callback_and_message_with_dedupe(self):
        client = StructuredClient(
            [
                callback_update(101, cb_id="cb1"),
                text_update(102),
            ]
        )
        seen = []

        def on_update(ctx):
            seen.append((ctx.kind, ctx.update_id, ctx.callback_data, ctx.text))
            if ctx.kind == "callback":
                return TelegramReply(
                    toast="Готово", show_alert=False, suppress_reply=True
                )
            return TelegramReply(text="Ответ")

        bridge = self.bridge(client, on_update)
        self.assertEqual(bridge.poll_once(timeout=0), 2)
        self.assertEqual(
            client.get_updates_calls[0]["allowed_updates"],
            list(STRUCTURED_ALLOWED_UPDATES),
        )
        self.assertEqual(
            seen,
            [
                ("callback", 101, "menu", ""),
                ("message", 102, "", "Привет"),
            ],
        )
        self.assertEqual(client.answers, [("cb1", "Готово", False)])
        self.assertEqual(client.sent[-1][0], "42")
        self.assertEqual(client.sent[-1][1], "Ответ")
        self.assertEqual(bridge.offset, 103)

        # Redelivered update id is deduplicated.
        client.updates = [text_update(102)]
        self.assertEqual(bridge.poll_once(timeout=0), 0)
        self.assertEqual(
            self.store.mark_update_seen(102), False
        )

    def test_failure_replies_per_update_kind(self):
        client = StructuredClient()

        def boom(ctx):
            raise RuntimeError("boom")

        bridge = self.bridge(client, boom)
        self.assertTrue(bridge._handle_structured(text_update(1), 1))
        self.assertEqual(client.sent[-1][1], "⚠️ Не удалось обработать запрос. Попробуйте ещё раз.")
        self.assertTrue(bridge._handle_structured(callback_update(2), 2))
        self.assertEqual(
            client.answers[-1],
            ("cb1", "Не удалось выполнить действие", True),
        )

    def test_empty_on_update_reply_is_handled_without_send(self):
        client = StructuredClient()
        bridge = self.bridge(client, lambda ctx: None)
        self.assertTrue(bridge._handle_structured(text_update(1), 1))
        self.assertEqual(client.sent, [])

    def test_legacy_poll_does_not_request_structured_updates(self):
        client = StructuredClient([text_update(10)])
        calls = []
        bridge = TelegramBridge(
            self.settings,
            None,
            lambda user_id, text: calls.append((user_id, text)) or "ok",
            client=client,
        )
        self.assertEqual(bridge.poll_once(timeout=0), 1)
        self.assertIsNone(client.get_updates_calls[0]["allowed_updates"])
        self.assertEqual(calls, [("tg:42", "Привет")])

    def test_allowed_chat_filter_only_applies_to_legacy(self):
        settings = Settings(
            telegram_bridge_enabled=True,
            telegram_allowed_chat_ids="999",
        )
        client = StructuredClient([text_update(1)])
        calls = []
        bridge = TelegramBridge(
            settings,
            None,
            lambda user_id, text: calls.append(text) or "ok",
            client=client,
        )
        self.assertEqual(bridge.poll_once(timeout=0), 0)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
