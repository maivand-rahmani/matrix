import threading
import time
import unittest
from types import SimpleNamespace

from matrix_alice.config import Settings
from matrix_alice.core.text.processing import shorten_for_voice
from matrix_alice.integrations.storage.outbox_store import OutboxStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.dialogue.delivery import DeliveryService


class FakeYandex:
    def __init__(self, available=True):
        self.available = available
        self.said = []
        self.commands = []
        self.fail_say = False
        self.fail_command = False
        self.event = threading.Event()

    def say(self, text):
        if self.fail_say:
            raise RuntimeError("say failed")
        self.said.append(text)
        self.event.set()
        return 1

    def send_command(self, text):
        if self.fail_command:
            raise RuntimeError("command failed")
        self.commands.append(text)
        self.event.set()


def make_state(dialog_mode=True, closed=False, busy=False):
    return SimpleNamespace(
        dialog_mode=dialog_mode,
        closed=closed,
        busy=busy,
        last_answer="",
        answer_ready=False,
        last_progress="",
    )


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.yandex = FakeYandex()
        self.settings = Settings(max_tts=20, answer_trigger_delay=0.0)
        self.delivery = DeliveryService(self.yandex, self.settings)

    def test_tts_normalizes_truncates_and_deduplicates(self):
        self.assertTrue(self.delivery.tts("  привет   мир  "))
        self.assertEqual(self.yandex.said, ["привет мир"])
        self.yandex.said.clear()
        self.assertTrue(self.delivery.tts("привет мир"))
        self.assertEqual(self.yandex.said, [])

        self.delivery2 = DeliveryService(
            FakeYandex(), Settings(max_tts=5, answer_trigger_delay=0.0)
        )
        self.assertTrue(self.delivery2.tts("абвгдеёж"))
        self.assertEqual(self.delivery2.yandex.said, ["абвгд"])

    def test_tts_unavailable_and_failure(self):
        unavailable = DeliveryService(
            FakeYandex(available=False), self.settings
        )
        self.assertFalse(unavailable.tts("привет"))
        self.yandex.fail_say = True
        self.assertFalse(self.delivery.tts("другой текст"))
        self.assertFalse(self.delivery.tts(""))

    def test_command(self):
        self.assertTrue(self.delivery.command("скажи ответ"))
        self.assertEqual(self.yandex.commands, ["скажи ответ"])
        self.yandex.fail_command = True
        self.assertFalse(self.delivery.command("ещё"))
        unavailable = DeliveryService(
            FakeYandex(available=False), self.settings
        )
        self.assertFalse(unavailable.command("скажи ответ"))

    def test_deliver_answer_push_mode(self):
        st = make_state(dialog_mode=False)
        self.delivery.deliver_answer(st, "ответ", threading.Event())
        self.assertEqual(st.last_answer, "ответ")
        self.assertTrue(st.answer_ready)
        self.assertEqual(self.yandex.said, ["ответ"])

        self.yandex.said.clear()
        claimed = threading.Event()
        claimed.set()
        self.delivery.deliver_answer(make_state(dialog_mode=False), "другой", claimed)
        self.assertEqual(self.yandex.said, [])

    def test_deliver_answer_dialog_mode_triggers_skill(self):
        st = make_state(dialog_mode=True)
        self.delivery.deliver_answer(st, "ответ", threading.Event())
        self.assertTrue(self.yandex.event.wait(1))
        self.assertEqual(self.yandex.commands, [self.settings.answer_command])
        self.assertTrue(st.answer_ready)

    def test_dialog_mode_falls_back_to_tts(self):
        self.yandex.fail_command = True
        st = make_state(dialog_mode=True)
        self.delivery.deliver_answer(st, "ответ", threading.Event())
        self.assertTrue(self.yandex.event.wait(1))
        self.assertEqual(self.yandex.said, ["ответ"])
        self.assertFalse(st.answer_ready)

    def test_inline_claimed_skips_dialog_trigger(self):
        st = make_state(dialog_mode=True)
        claimed = threading.Event()
        claimed.set()
        self.delivery.deliver_answer_to_skill(st, "ответ", claimed)
        self.assertEqual(self.yandex.commands, [])
        self.assertEqual(self.yandex.said, [])

    def test_dialog_mode_guards(self):
        for kwargs in (
            {"dialog_mode": False},
            {"closed": True},
            {"busy": True},
        ):
            st = make_state(**kwargs)
            self.delivery.deliver_answer_to_skill(st, "ответ")
        st = make_state()
        st.last_answer = "другой"
        self.delivery.deliver_answer_to_skill(st, "ответ")
        self.assertEqual(self.yandex.commands, [])
        self.assertEqual(self.yandex.said, [])


class FakeTelegram:
    def __init__(self, available=True, result=True, error=None):
        self.available = available
        self.result = result
        self.error = error
        self.sent = []
        self.event = threading.Event()

    def send(self, user_id, text, **kwargs):
        self.sent.append((user_id, text, kwargs))
        self.event.set()
        if self.error is not None:
            raise self.error
        return self.result


class FakePreferences:
    def __init__(self, quiet=False, prefer=False, error=None):
        self.quiet = quiet
        self.prefer = prefer
        self.error = error

    def is_quiet(self, user_id):
        if self.error is not None:
            raise self.error
        return self.quiet

    def prefer_telegram(self, user_id):
        if self.error is not None:
            raise self.error
        return self.prefer


def rich_state(**overrides):
    data = {
        "dialog_mode": True,
        "closed": False,
        "busy": False,
        "last_answer": "",
        "answer_ready": False,
        "last_progress": "",
        "user_id": "u1",
        "transport": "yandex",
        "force_telegram": False,
        "last_full_answer": "",
        "silent_progress": False,
        "background_task": False,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


class DeliveryIntegrationTests(unittest.TestCase):
    def test_telegram_transport_routes_only_to_telegram(self):
        yandex = FakeYandex()
        settings = Settings(max_tts=500, answer_trigger_delay=0.0)
        telegram = FakeTelegram()
        delivery = DeliveryService(yandex, settings, telegram=telegram)
        st = rich_state(transport="telegram", dialog_mode=False)
        delivery.deliver_answer(st, "ответ", threading.Event())
        self.assertTrue(telegram.event.wait(2))
        self.assertEqual(telegram.sent[0][0], "u1")
        self.assertEqual(telegram.sent[0][1], "ответ")
        self.assertEqual(st.last_answer, "ответ")
        self.assertTrue(st.answer_ready)
        self.assertEqual(yandex.said, [])
        self.assertEqual(yandex.commands, [])

    def test_inline_claimed_skips_telegram_delivery(self):
        yandex = FakeYandex()
        settings = Settings(max_tts=500, answer_trigger_delay=0.0)
        telegram = FakeTelegram()
        delivery = DeliveryService(yandex, settings, telegram=telegram)
        claimed = threading.Event()
        claimed.set()
        st = rich_state(transport="telegram")
        delivery._deliver_telegram_only(st, "ответ", claimed, "u1")
        self.assertEqual(telegram.sent, [])
        delivery.deliver_answer(st, "ответ", claimed)
        time.sleep(0.05)
        self.assertEqual(telegram.sent, [])
        self.assertEqual(yandex.said, [])

    def test_force_telegram_and_preference_routing(self):
        yandex = FakeYandex()
        settings = Settings(max_tts=500, answer_trigger_delay=0.0)
        telegram = FakeTelegram()
        delivery = DeliveryService(yandex, settings, telegram=telegram)
        st = rich_state(force_telegram=True)
        delivery.deliver_answer(st, "ответ", threading.Event())
        self.assertTrue(telegram.event.wait(2))
        self.assertEqual(telegram.sent[0][1], "ответ")
        self.assertEqual(st.last_answer, "ответ")
        self.assertEqual(yandex.commands, [])
        self.assertEqual(yandex.said, [])

        for prefs in (
            FakePreferences(quiet=True),
            FakePreferences(prefer=True),
        ):
            with self.subTest(prefs=prefs):
                yandex = FakeYandex()
                settings = Settings(max_tts=500, answer_trigger_delay=0.0)
                telegram = FakeTelegram()
                delivery = DeliveryService(
                    yandex, settings, telegram=telegram, preferences=prefs
                )
                st = rich_state()
                delivery.deliver_answer(st, "ответ", threading.Event())
                self.assertTrue(telegram.event.wait(2))
                self.assertEqual(telegram.sent[0][1], "ответ")
                self.assertEqual(yandex.commands, [])

    def test_preference_errors_are_ignored(self):
        yandex = FakeYandex()
        settings = Settings(max_tts=500, answer_trigger_delay=0.0)
        telegram = FakeTelegram()
        prefs = FakePreferences(error=RuntimeError("prefs down"))
        delivery = DeliveryService(
            yandex, settings, telegram=telegram, preferences=prefs
        )
        st = rich_state(dialog_mode=False)
        delivery.deliver_answer(st, "ответ", threading.Event())
        self.assertEqual(yandex.said, ["ответ"])
        self.assertEqual(telegram.sent, [])

    def test_long_answer_sends_full_text_and_speaks_summary(self):
        yandex = FakeYandex()
        full = (
            "Первое предложение. Второе предложение! "
            "Третье предложение очень длинное. " * 3
        )
        settings = Settings(
            max_tts=1200,
            telegram_long_answer_threshold=20,
            answer_trigger_delay=0.0,
        )
        telegram = FakeTelegram()
        delivery = DeliveryService(yandex, settings, telegram=telegram)
        st = rich_state(dialog_mode=False)
        delivery.deliver_answer(st, full, threading.Event())
        self.assertEqual(telegram.sent[0][1], full)
        summary = shorten_for_voice(full, max_chars=400)
        self.assertEqual(st.last_full_answer, full)
        self.assertEqual(st.last_answer, summary)
        self.assertEqual(yandex.said, [summary])

    def test_long_answer_send_failure_keeps_full_answer(self):
        yandex = FakeYandex()
        full = (
            "Первое предложение. Второе предложение! "
            "Третье предложение очень длинное. " * 3
        )
        settings = Settings(
            max_tts=1200,
            telegram_long_answer_threshold=20,
            answer_trigger_delay=0.0,
        )
        telegram = FakeTelegram(result=False)
        delivery = DeliveryService(yandex, settings, telegram=telegram)
        st = rich_state(dialog_mode=False)
        delivery.deliver_answer(st, full, threading.Event())
        self.assertEqual(telegram.sent[0][1], full)
        self.assertEqual(st.last_full_answer, "")
        self.assertEqual(st.last_answer, full)
        self.assertEqual(yandex.said, [" ".join(full.split())])

    def test_long_answer_threshold_disabled(self):
        yandex = FakeYandex()
        text = "а" * 50
        settings = Settings(
            max_tts=500,
            telegram_long_answer_threshold=0,
            answer_trigger_delay=0.0,
        )
        telegram = FakeTelegram()
        delivery = DeliveryService(yandex, settings, telegram=telegram)
        st = rich_state(dialog_mode=False)
        delivery.deliver_answer(st, text, threading.Event())
        self.assertEqual(telegram.sent, [])
        self.assertEqual(st.last_full_answer, "")
        self.assertEqual(yandex.said, [text])

    def test_dialog_yandex_failure_falls_back_to_telegram(self):
        yandex = FakeYandex()
        yandex.fail_command = True
        yandex.fail_say = True
        settings = Settings(max_tts=500, answer_trigger_delay=0.0)
        telegram = FakeTelegram()
        delivery = DeliveryService(yandex, settings, telegram=telegram)
        st = rich_state(dialog_mode=True)
        st.last_answer = "ответ"
        delivery.deliver_answer(st, "ответ", threading.Event())
        self.assertTrue(telegram.event.wait(2))
        self.assertEqual(telegram.sent[0][1], "ответ")
        self.assertFalse(st.answer_ready)
        self.assertEqual(delivery._failed, [])

    def test_push_yandex_failure_falls_back_to_telegram(self):
        yandex = FakeYandex()
        yandex.fail_say = True
        settings = Settings(max_tts=500, answer_trigger_delay=0.0)
        telegram = FakeTelegram()
        delivery = DeliveryService(yandex, settings, telegram=telegram)
        st = rich_state(dialog_mode=False)
        delivery.deliver_answer(st, "ответ", threading.Event())
        self.assertTrue(telegram.event.wait(2))
        self.assertEqual(telegram.sent[0][1], "ответ")
        self.assertEqual(delivery._failed, [])

    def test_failed_delivery_retry_queue(self):
        yandex = FakeYandex()
        yandex.fail_command = True
        yandex.fail_say = True
        settings = Settings(max_tts=500, answer_trigger_delay=0.0)
        delivery = DeliveryService(yandex, settings)
        st = rich_state(dialog_mode=True)
        st.last_answer = "ответ"
        delivery.deliver_answer_to_skill(st, "ответ")
        self.assertEqual(delivery._failed, [("u1", "ответ", 0)])

        self.assertEqual(delivery.retry_failed(), 0)
        self.assertEqual(delivery._failed, [("u1", "ответ", 1)])

        telegram = FakeTelegram()
        delivery.telegram = telegram
        self.assertEqual(delivery.retry_failed(), 1)
        self.assertEqual(delivery._failed, [])
        self.assertEqual(telegram.sent[0][1], "ответ")
        self.assertEqual(delivery.retry_failed(), 0)



class OutboxStoreTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.now = [1000.0]
        self.store = OutboxStore(
            self.db,
            backoff_base=2.0,
            backoff_cap=10.0,
            max_attempts=3,
            now_fn=lambda: self.now[0],
        )

    def tearDown(self):
        self.db.close()

    def test_enqueue_dedupe_and_field_roundtrip(self):
        first = self.store.enqueue(
            "telegram",
            "u1",
            "привет",
            payload={"disable_notification": True},
            parse_mode="HTML",
            buttons=[[{"text": "Да", "callback_data": "yes"}]],
            dedupe_key="answer-1",
            now=1000.0,
        )
        self.assertGreater(first, 0)
        duplicate = self.store.enqueue(
            "telegram",
            "u1",
            "другой текст",
            dedupe_key="answer-1",
            now=1001.0,
        )
        self.assertEqual(duplicate, first)
        self.assertEqual(self.store.count(), 1)
        entry = self.store.get(first)
        self.assertEqual(entry["channel"], "telegram")
        self.assertEqual(entry["recipient"], "u1")
        self.assertEqual(entry["text"], "привет")
        self.assertEqual(entry["payload"], {"disable_notification": True})
        self.assertEqual(entry["parse_mode"], "HTML")
        self.assertEqual(
            entry["buttons"], [[{"text": "Да", "callback_data": "yes"}]]
        )
        self.assertEqual(entry["dedupe_key"], "answer-1")
        self.assertEqual(entry["status"], "pending")
        self.assertEqual(entry["attempts"], 0)
        self.assertEqual(entry["max_attempts"], 3)
        self.assertEqual(entry["next_attempt_at"], 1000.0)
        self.assertEqual(entry["created_at"], 1000.0)
        self.assertIsNone(entry["delivered_at"])

        # Multiple entries without a dedupe key are allowed.
        a = self.store.enqueue("telegram", "u1", "a", now=1000.0)
        b = self.store.enqueue("telegram", "u1", "b", now=1000.0)
        self.assertNotEqual(a, b)
        self.assertEqual(self.store.count(), 3)

    def test_pending_due_claim_and_deliver(self):
        due = self.store.enqueue("telegram", "u1", "a", now=1000.0)
        later = self.store.enqueue(
            "telegram", "u1", "b", now=1000.0, next_attempt_at=2000.0
        )
        self.assertEqual(
            [entry["id"] for entry in self.store.pending_due(1000.0)],
            [due],
        )
        self.assertEqual(self.store.pending_due(2000.0, limit=1), [
            self.store.get(due)
        ])
        self.assertEqual(self.store.pending_due(2000.0, limit=0), [])

        self.assertTrue(self.store.mark_sending(due, now=1000.0))
        self.assertFalse(self.store.claim(due, now=1000.0))
        self.assertFalse(
            self.store.mark_sending(due, now=1000.0)
        )
        self.assertEqual(
            [entry["id"] for entry in self.store.pending_due(2000.0)],
            [later],
        )
        self.assertTrue(self.store.mark_delivered(due, now=1005.0))
        self.assertFalse(self.store.mark_delivered(due, now=1006.0))
        entry = self.store.get(due)
        self.assertEqual(entry["status"], "delivered")
        self.assertEqual(entry["delivered_at"], 1005.0)
        self.assertEqual(entry["updated_at"], 1005.0)
        stats = self.store.stats()
        self.assertEqual(stats["delivered"], 1)
        self.assertEqual(stats["pending"], 1)
        self.assertEqual(stats["total"], 2)
        self.assertEqual(self.store.count(), 2)
        self.assertEqual(self.store.count("delivered"), 1)

    def test_mark_failed_backoff_cap_and_max_attempts(self):
        entry_id = self.store.enqueue(
            "telegram", "u1", "a", now=1000.0, max_attempts=4
        )
        self.assertTrue(self.store.mark_failed(entry_id, "err1", now=1000.0))
        entry = self.store.get(entry_id)
        self.assertEqual(entry["status"], "failed")
        self.assertEqual(entry["attempts"], 1)
        self.assertEqual(entry["last_error"], "err1")
        self.assertEqual(entry["next_attempt_at"], 1002.0)
        self.assertEqual(self.store.pending_due(1001.0), [])
        self.assertEqual(
            [row["id"] for row in self.store.pending_due(1002.0)],
            [entry_id],
        )

        self.assertTrue(self.store.mark_failed(entry_id, "err2", now=1002.0))
        entry = self.store.get(entry_id)
        self.assertEqual(entry["attempts"], 2)
        self.assertEqual(entry["next_attempt_at"], 1006.0)

        self.assertTrue(self.store.mark_failed(entry_id, "err3", now=1006.0))
        entry = self.store.get(entry_id)
        self.assertEqual(entry["attempts"], 3)
        # 2 * 2**2 = 8 capped at 10 would be 8; next failure reaches 10.
        self.assertEqual(entry["next_attempt_at"], 1014.0)

        self.assertTrue(self.store.mark_failed(entry_id, "err4", now=1014.0))
        entry = self.store.get(entry_id)
        self.assertEqual(entry["attempts"], 4)
        self.assertEqual(entry["status"], "failed")
        self.assertEqual(entry["next_attempt_at"], 1014.0)
        self.assertEqual(self.store.pending_due(100000.0), [])

        capped = self.store.enqueue(
            "telegram", "u1", "b", now=1000.0, max_attempts=5
        )
        for step, now in enumerate((1000.0, 1002.0, 1006.0)):
            self.store.mark_failed(capped, f"e{step}", now=now)
        entry = self.store.get(capped)
        self.assertEqual(entry["attempts"], 3)
        self.assertEqual(entry["next_attempt_at"], 1014.0)  # 2 * 2**2 = 8
        self.store.mark_failed(capped, "e3", now=1014.0)
        entry = self.store.get(capped)
        self.assertEqual(entry["attempts"], 4)
        self.assertEqual(entry["next_attempt_at"], 1024.0)  # 16 capped to 10

    def test_settings_backoff_and_max_attempts_via_getattr(self):
        db = SqliteDatabase(":memory:")
        try:
            settings = SimpleNamespace(
                delivery_outbox_backoff_base=3.0,
                delivery_outbox_backoff_max=6.0,
                delivery_outbox_max_attempts=4,
            )
            store = OutboxStore(db, settings, now_fn=lambda: 500.0)
            self.assertEqual(store.backoff_base, 3.0)
            self.assertEqual(store.backoff_cap, 6.0)
            self.assertEqual(store.max_attempts, 4)
            entry_id = store.enqueue("telegram", "u1", "a")
            self.assertEqual(store.get(entry_id)["max_attempts"], 4)
            store.mark_failed(entry_id, "x")
            self.assertEqual(store.get(entry_id)["next_attempt_at"], 503.0)
            store.mark_failed(entry_id, "y", now=503.0)
            self.assertEqual(store.get(entry_id)["next_attempt_at"], 509.0)
            store.mark_failed(entry_id, "z", now=509.0)
            self.assertEqual(store.get(entry_id)["next_attempt_at"], 515.0)
        finally:
            db.close()

    def test_purge_delivered_old_and_migration(self):
        delivered = self.store.enqueue("telegram", "u1", "old", now=1000.0)
        self.store.mark_delivered(delivered, now=1000.0)
        recent = self.store.enqueue("telegram", "u1", "new", now=1000.0)
        self.store.mark_delivered(recent, now=5000.0)
        pending = self.store.enqueue("telegram", "u1", "wait", now=1000.0)
        failed = self.store.enqueue(
            "telegram", "u1", "bad", now=1000.0, max_attempts=1
        )
        self.store.mark_failed(failed, "nope", now=1000.0)

        self.assertEqual(
            self.store.purge_delivered(older_than=1000.0, now=5500.0), 1
        )
        self.assertIsNone(self.store.get(delivered))
        self.assertIsNotNone(self.store.get(recent))
        self.assertEqual(
            self.store.purge_delivered(older_than=0.0, now=5500.0), 1
        )
        self.assertEqual(
            self.store.purge_old(max_age=1000.0, now=6000.0), 1
        )
        self.assertIsNone(self.store.get(failed))
        self.assertIsNotNone(self.store.get(pending))

        legacy_db = SqliteDatabase(":memory:")
        try:
            legacy_db.executescript(
                "CREATE TABLE delivery_outbox ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT)"
            )
            migrated = OutboxStore(legacy_db, now_fn=lambda: 1000.0)
            migrated_id = migrated.enqueue(
                "telegram", "u2", "after migration", now=1000.0
            )
            entry = migrated.get(migrated_id)
            self.assertEqual(entry["recipient"], "u2")
            self.assertEqual(entry["status"], "pending")
            self.assertEqual(entry["max_attempts"], 5)
        finally:
            legacy_db.close()

    def test_bridge_state_offset_roundtrip(self):
        self.assertIsNone(self.store.get_telegram_offset())
        self.store.set_telegram_offset(41)
        self.assertEqual(self.store.get_telegram_offset(), 41)
        self.store.save_offset(42)
        self.assertEqual(self.store.get_telegram_offset(), 42)
        self.store.set_state("other", "value")
        self.assertEqual(self.store.get_state("other"), "value")
        self.assertEqual(self.store.get_state("missing", "fallback"), "fallback")


class FakeSendMessageTelegram:
    def __init__(self):
        self.available = True
        self.sent = []

    def send_message(self, user_id, text, **kwargs):
        self.sent.append((user_id, text, kwargs))
        return True


class BrokenOutbox:
    def enqueue(self, *args, **kwargs):
        raise RuntimeError("outbox unavailable")


class DeliveryOutboxTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.store = OutboxStore(
            self.db,
            backoff_base=2.0,
            backoff_cap=10.0,
            max_attempts=3,
            now_fn=lambda: 1000.0,
        )
        self.settings = Settings(max_tts=500, answer_trigger_delay=0.0)

    def tearDown(self):
        self.db.close()

    def _failing_delivery(self, **kwargs):
        yandex = FakeYandex()
        yandex.fail_command = True
        yandex.fail_say = True
        return DeliveryService(
            yandex, self.settings, outbox=self.store, **kwargs
        )

    def _queue_failed_answer(self, delivery):
        st = rich_state(dialog_mode=True, current_job_id="job1")
        st.last_answer = "ответ"
        delivery.deliver_answer_to_skill(st, "ответ")
        return st

    def test_failure_persists_to_outbox_with_dedupe(self):
        delivery = self._failing_delivery()
        st = self._queue_failed_answer(delivery)
        self.assertEqual(delivery._failed, [])
        self.assertEqual(self.store.count(), 1)
        entry = self.store.get(1)
        self.assertEqual(entry["channel"], "telegram")
        self.assertEqual(entry["recipient"], "u1")
        self.assertEqual(entry["text"], "ответ")
        self.assertIsNotNone(entry["dedupe_key"])
        self.assertEqual(DeliveryService._answer_dedupe_key(st, "u1", "ответ"),
                         entry["dedupe_key"])

        delivery.deliver_answer_to_skill(st, "ответ")
        self.assertEqual(self.store.count(), 1)

    def test_retry_outbox_delivers_and_marks_delivered(self):
        delivery = self._failing_delivery()
        self._queue_failed_answer(delivery)
        telegram = FakeTelegram()
        delivery.telegram = telegram
        self.assertEqual(delivery.retry_outbox(now=1000.0), 1)
        self.assertEqual(telegram.sent[0][0], "u1")
        self.assertEqual(telegram.sent[0][1], "ответ")
        entry = self.store.get(1)
        self.assertEqual(entry["status"], "delivered")
        self.assertEqual(entry["delivered_at"], 1000.0)
        self.assertEqual(self.store.stats()["delivered"], 1)
        self.assertEqual(delivery.retry_outbox(now=2000.0), 0)

    def test_retry_outbox_failure_backoff_and_max_attempts(self):
        delivery = self._failing_delivery()
        self._queue_failed_answer(delivery)
        telegram = FakeTelegram(result=False)
        delivery.telegram = telegram

        self.assertEqual(delivery.retry_outbox(now=1000.0), 0)
        entry = self.store.get(1)
        self.assertEqual(entry["status"], "failed")
        self.assertEqual(entry["attempts"], 1)
        self.assertEqual(entry["next_attempt_at"], 1002.0)

        self.assertEqual(delivery.retry_outbox(now=1001.0), 0)
        self.assertEqual(len(telegram.sent), 1)

        self.assertEqual(delivery.retry_outbox(now=1002.0), 0)
        entry = self.store.get(1)
        self.assertEqual(entry["attempts"], 2)
        self.assertEqual(entry["next_attempt_at"], 1006.0)

        self.assertEqual(delivery.retry_outbox(now=1006.0), 0)
        entry = self.store.get(1)
        self.assertEqual(entry["attempts"], 3)
        self.assertEqual(len(telegram.sent), 3)

        self.assertEqual(delivery.retry_outbox(now=100000.0), 0)
        self.assertEqual(len(telegram.sent), 3)
        self.assertEqual(delivery._failed, [])

    def test_outbox_delivery_passes_buttons_parse_mode_and_send_message(self):
        entry_id = self.store.enqueue(
            "telegram",
            "u1",
            "кнопки",
            parse_mode="HTML",
            buttons=[[{"text": "Да", "callback_data": "yes"}]],
            payload={"disable_notification": True},
            now=1000.0,
        )
        yandex = FakeYandex()
        delivery = DeliveryService(yandex, self.settings, outbox=self.store)
        telegram = FakeTelegram()
        delivery.telegram = telegram
        self.assertEqual(delivery.retry_outbox(now=1000.0), 1)
        self.assertEqual(telegram.sent[0][2]["parse_mode"], "HTML")
        self.assertEqual(
            telegram.sent[0][2]["buttons"],
            [[{"text": "Да", "callback_data": "yes"}]],
        )
        self.assertTrue(telegram.sent[0][2]["disable_notification"])
        self.assertEqual(self.store.get(entry_id)["status"], "delivered")

        second_id = self.store.enqueue(
            "telegram", "u2", "через send_message", now=1000.0
        )
        channel = FakeSendMessageTelegram()
        delivery.telegram = channel
        self.assertEqual(delivery.retry_outbox(now=1000.0), 1)
        self.assertEqual(channel.sent[0][0], "u2")
        self.assertEqual(channel.sent[0][1], "через send_message")
        self.assertEqual(self.store.get(second_id)["status"], "delivered")

    def test_retry_worker_processes_outbox_and_stops(self):
        delivery = self._failing_delivery()
        self._queue_failed_answer(delivery)
        telegram = FakeTelegram()
        delivery.telegram = telegram
        self.assertTrue(delivery.start_retry_worker(interval=0.05))
        self.assertFalse(delivery.start_retry_worker(interval=0.05))
        self.assertTrue(telegram.event.wait(2))
        delivery.stop_retry_worker()
        self.assertFalse(delivery.retry_worker_running)
        self.assertEqual(telegram.sent[0][1], "ответ")
        self.assertEqual(self.store.stats()["delivered"], 1)

    def test_retry_failed_includes_outbox(self):
        delivery = self._failing_delivery()
        self._queue_failed_answer(delivery)
        telegram = FakeTelegram()
        delivery.telegram = telegram
        self.assertEqual(delivery.retry_failed(), 1)
        self.assertEqual(telegram.sent[0][1], "ответ")
        self.assertEqual(self.store.count("delivered"), 1)

    def test_outbox_enqueue_error_falls_back_to_memory(self):
        yandex = FakeYandex()
        yandex.fail_command = True
        yandex.fail_say = True
        delivery = DeliveryService(
            yandex,
            self.settings,
            outbox=BrokenOutbox(),
        )
        st = rich_state(dialog_mode=True, current_job_id="job-broken")
        st.last_answer = "ответ"
        delivery.deliver_answer_to_skill(st, "ответ")
        self.assertEqual(delivery._failed, [("u1", "ответ", 0)])

    def test_long_answer_failure_persists_to_outbox(self):
        yandex = FakeYandex()
        full = (
            "Первое предложение. Второе предложение! "
            "Третье предложение очень длинное. " * 3
        )
        settings = Settings(
            max_tts=1200,
            telegram_long_answer_threshold=20,
            answer_trigger_delay=0.0,
        )
        delivery = DeliveryService(
            yandex, settings, telegram=FakeTelegram(result=False), outbox=self.store
        )
        st = rich_state(dialog_mode=False, current_job_id="job-long")
        delivery.deliver_answer(st, full, threading.Event())
        self.assertEqual(self.store.count(), 1)
        entry = self.store.get(1)
        self.assertEqual(entry["text"], full.strip())
        self.assertEqual(entry["recipient"], "u1")


if __name__ == "__main__":
    unittest.main()
