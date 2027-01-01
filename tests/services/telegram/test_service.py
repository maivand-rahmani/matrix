import unittest

from matrix_alice.config import Settings
from matrix_alice.integrations.storage.outbox_store import OutboxStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.telegram.service import TelegramBridge


def make_settings(**overrides):
    base = {
        "telegram_bridge_enabled": True,
        "telegram_poll_timeout": 0,
        "telegram_allowed_chat_ids": "",
    }
    base.update(overrides)
    return Settings(**base)


class FakeTelegramClient:
    def __init__(self, updates=None):
        self.available = True
        self.updates = list(updates or [])
        self.get_updates_calls = []
        self.sent = []
        self.callback_answers = []

    def get_updates(self, offset=None, timeout=25, allowed_updates=None):
        self.get_updates_calls.append(
            {
                "offset": offset,
                "timeout": timeout,
                "allowed_updates": allowed_updates,
            }
        )
        if offset is not None:
            self.updates = [
                update
                for update in self.updates
                if not (
                    isinstance(update, dict)
                    and isinstance(update.get("update_id"), int)
                    and update["update_id"] < offset
                )
            ]
        updates, self.updates = self.updates, []
        return updates

    def send_text(
        self,
        chat_id,
        text,
        *,
        reply_markup=None,
        parse_mode=None,
        disable_notification=False,
    ):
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

    def answer_callback_query(self, callback_query_id, text=None):
        self.callback_answers.append((callback_query_id, text))
        return {"ok": True, "result": True}


class BrokenOffsetStore:
    def get_telegram_offset(self):
        raise RuntimeError("read failed")

    def set_telegram_offset(self, offset):
        raise RuntimeError("write failed")


class GenericStateStore:
    def __init__(self):
        self.data = {}

    def get_state(self, key, default=None):
        return self.data.get(key, default)

    def set_state(self, key, value):
        self.data[key] = str(value)


def message_update(update_id, chat_id=123, text="Привет"):
    return {
        "update_id": update_id,
        "message": {"chat": {"id": chat_id}, "text": text},
    }


class TelegramBridgeStateTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.store = OutboxStore(self.db, now_fn=lambda: 1000.0)

    def tearDown(self):
        self.db.close()

    def test_offset_persisted_loaded_and_no_duplicate_processing(self):
        fake = FakeTelegramClient([message_update(10)])
        calls = []

        def on_message(user_id, text):
            calls.append((user_id, text))
            return "Ответ"

        bridge = TelegramBridge(
            make_settings(),
            None,
            on_message,
            client=fake,
            state_store=self.store,
        )
        self.assertIsNone(bridge.offset)
        self.assertEqual(bridge.poll_once(timeout=0), 1)
        self.assertEqual(calls, [("tg:123", "Привет")])
        self.assertEqual(bridge.offset, 11)
        self.assertEqual(self.store.get_telegram_offset(), 11)
        self.assertEqual(fake.sent[0]["text"], "Ответ")

        # A new bridge (process restart) loads the stored offset and must not
        # process the already acknowledged update again.
        fake2 = FakeTelegramClient([message_update(10)])
        bridge2 = TelegramBridge(
            make_settings(),
            None,
            on_message,
            client=fake2,
            state_store=self.store,
        )
        self.assertEqual(bridge2.offset, 11)
        self.assertEqual(bridge2.poll_once(timeout=0), 0)
        self.assertEqual(fake2.get_updates_calls[0]["offset"], 11)
        self.assertEqual(calls, [("tg:123", "Привет")])
        self.assertEqual(self.store.get_telegram_offset(), 11)

        # Next update continues from the persisted offset.
        fake2.updates = [message_update(11, chat_id=456, text="Далее")]
        self.assertEqual(bridge2.poll_once(timeout=0), 1)
        self.assertEqual(bridge2.offset, 12)
        self.assertEqual(self.store.get_telegram_offset(), 12)
        self.assertEqual(calls[-1], ("tg:456", "Далее"))

    def test_multiple_updates_persist_highest_offset(self):
        fake = FakeTelegramClient(
            [
                message_update(20, text="один"),
                message_update(25, text="два"),
            ]
        )
        calls = []
        bridge = TelegramBridge(
            make_settings(),
            None,
            lambda user_id, text: calls.append((user_id, text)) or "ok",
            client=fake,
            state_store=self.store,
        )
        self.assertEqual(bridge.poll_once(timeout=0), 2)
        self.assertEqual(bridge.offset, 26)
        self.assertEqual(self.store.get_telegram_offset(), 26)
        self.assertEqual(len(calls), 2)

    def test_outbox_alias_and_start_reloads_offset(self):
        self.store.set_telegram_offset(50)
        fake = FakeTelegramClient()
        disabled = make_settings(telegram_bridge_enabled=False)
        bridge = TelegramBridge(
            disabled,
            None,
            lambda user_id, text: "ok",
            client=fake,
            outbox=self.store,
        )
        self.assertEqual(bridge.offset, 50)

        self.store.set_telegram_offset(77)
        self.assertFalse(bridge.start())
        self.assertEqual(bridge.offset, 77)

        self.store.set_telegram_offset(80)
        enabled = TelegramBridge(
            make_settings(),
            None,
            lambda user_id, text: "ok",
            client=FakeTelegramClient(),
            outbox=self.store,
        )
        self.assertEqual(enabled.offset, 80)

    def test_broken_state_store_does_not_interrupt_polling(self):
        fake = FakeTelegramClient([message_update(5)])
        bridge = TelegramBridge(
            make_settings(),
            None,
            lambda user_id, text: "ok",
            client=fake,
            state_store=BrokenOffsetStore(),
        )
        self.assertIsNone(bridge.offset)
        self.assertEqual(bridge.poll_once(timeout=0), 1)
        self.assertEqual(bridge.offset, 6)

    def test_generic_state_store_fallback(self):
        generic = GenericStateStore()
        generic.set_state("telegram_update_offset", "30")
        fake = FakeTelegramClient([message_update(30)])
        calls = []
        bridge = TelegramBridge(
            make_settings(),
            None,
            lambda user_id, text: calls.append((user_id, text)) or "ok",
            client=fake,
            state_store=generic,
        )
        self.assertEqual(bridge.offset, 30)
        self.assertEqual(bridge.poll_once(timeout=0), 1)
        self.assertEqual(bridge.offset, 31)
        self.assertEqual(
            generic.data["telegram_update_offset"], "31"
        )
        self.assertEqual(fake.get_updates_calls[0]["offset"], 30)
        self.assertEqual(calls, [("tg:123", "Привет")])


if __name__ == "__main__":
    unittest.main()
