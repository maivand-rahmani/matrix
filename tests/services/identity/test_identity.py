import random
import re
import unittest
from types import SimpleNamespace

from matrix_alice.config import Settings
from matrix_alice.core.dialogue.models import SpokenReply
from matrix_alice.core.identity import (
    CHANNEL_TELEGRAM,
    CHANNEL_YANDEX,
    STATUS_CONFLICT,
    STATUS_EXPIRED,
    STATUS_INVALID,
    STATUS_LINKED,
    STATUS_SAME_IDENTITY,
    STATUS_USED,
    channel_label,
    generate_link_code,
    normalize_channel,
    normalize_identity,
    normalize_link_code,
    parse_identity_command,
)
from matrix_alice.integrations.storage.identity_store import IdentityStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.identity import LinkService


class IdentityCoreTests(unittest.TestCase):
    def test_normalize_channel_and_identity(self):
        self.assertEqual(normalize_channel("tg"), CHANNEL_TELEGRAM)
        self.assertEqual(normalize_channel("Телеграм"), CHANNEL_TELEGRAM)
        self.assertEqual(normalize_channel("яндекс"), CHANNEL_YANDEX)
        self.assertEqual(channel_label("telegram"), "Telegram")
        self.assertEqual(channel_label("yandex"), "Яндекс")

        self.assertEqual(
            normalize_identity("tg:123"), (CHANNEL_TELEGRAM, "tg:123")
        )
        self.assertEqual(
            normalize_identity("123", "telegram"),
            (CHANNEL_TELEGRAM, "tg:123"),
        )
        self.assertEqual(
            normalize_identity("ya-user"), (CHANNEL_YANDEX, "ya-user")
        )

    def test_link_code_helpers(self):
        self.assertEqual(normalize_link_code(" 123-456 "), "123456")
        self.assertEqual(normalize_link_code("123 456"), "123456")
        self.assertIsNone(normalize_link_code("12345"))
        self.assertIsNone(normalize_link_code("12ab56"))
        self.assertIsNone(normalize_link_code(""))

        code = generate_link_code(rng=random.Random(7))
        self.assertEqual(len(code), 6)
        self.assertTrue(code.isdigit())

        class FixedRng:
            def randrange(self, upper):
                return upper - 1

        self.assertEqual(generate_link_code(6, rng=FixedRng()), "999999")

    def test_parse_identity_commands(self):
        self.assertEqual(
            parse_identity_command("Код привязки"), {"action": "create"}
        )
        self.assertEqual(
            parse_identity_command("Создай код привязки!"),
            {"action": "create"},
        )
        self.assertEqual(
            parse_identity_command("Привязать 123456"),
            {"action": "link", "code": "123456"},
        )
        self.assertEqual(
            parse_identity_command("Привяжи 123-456"),
            {"action": "link", "code": "123456"},
        )
        self.assertEqual(
            parse_identity_command("Привязать код 123456"),
            {"action": "link", "code": "123456"},
        )
        self.assertEqual(
            parse_identity_command("Отвязать профиль"),
            {"action": "unlink"},
        )
        self.assertEqual(
            parse_identity_command("мой профиль"),
            {"action": "profile"},
        )
        for phrase in ("", "привет", "привязать", "привязать 12345", "погода"):
            self.assertIsNone(parse_identity_command(phrase), phrase)

    def test_parsed_commands_are_independent(self):
        first = parse_identity_command("Код привязки")
        first["action"] = "changed"
        self.assertEqual(
            parse_identity_command("Код привязки"), {"action": "create"}
        )


class IdentityStoreTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.store = IdentityStore(self.db)

    def tearDown(self):
        self.db.close()

    def test_link_resolve_list_and_unlink(self):
        self.assertIsNone(self.store.get_canonical_id("missing"))
        canonical = self.store.link_identity(
            "ya-1", channel="yandex", linked_at=100.0
        )
        self.assertEqual(canonical, "ya-1")
        self.assertEqual(self.store.get_canonical_id("ya-1"), "ya-1")

        target = self.store.link_identity(
            "tg:42",
            channel="telegram",
            canonical_user_id="ya-1",
            linked_at=200.0,
        )
        self.assertEqual(target, "ya-1")
        self.assertEqual(self.store.get_canonical_id("42", "telegram"), "ya-1")

        records = self.store.list_identities("ya-1")
        self.assertEqual(
            [(record.channel, record.user_id) for record in records],
            [("telegram", "tg:42"), ("yandex", "ya-1")],
        )
        self.assertTrue(self.store.unlink_identity("tg:42"))
        self.assertIsNone(self.store.get_canonical_id("tg:42"))
        self.assertFalse(self.store.unlink_identity("tg:42"))

        self.store.link_identity("tg:99", canonical_user_id="ya-1")
        self.assertEqual(self.store.unlink_canonical("ya-1"), 2)
        self.assertEqual(self.store.all_identities(), [])

    def test_codes_are_single_use_at_store_level(self):
        self.store.save_link_code(
            "123456",
            "ya-code",
            created_at=10.0,
            expires_at=20.0,
        )
        record = self.store.get_code("123456")
        self.assertIsNotNone(record)
        self.assertFalse(record.used)
        self.assertFalse(record.is_expired(19.0))
        self.assertTrue(record.is_expired(20.0))

        self.assertTrue(self.store.consume_code("123456", 15.0))
        self.assertFalse(self.store.consume_code("123456", 16.0))
        self.assertTrue(self.store.get_code("123456").used)

    def test_migration_from_partial_legacy_tables_is_safe(self):
        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        db.executescript(
            """
            CREATE TABLE identities (
                user_id TEXT PRIMARY KEY,
                canonical_user_id TEXT
            );
            CREATE TABLE identity_link_codes (
                code TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                expires_at REAL NOT NULL
            );
            """
        )
        db.execute(
            "INSERT INTO identities (user_id, canonical_user_id) "
            "VALUES (?, ?)",
            ("legacy", "profile-1"),
        )
        db.execute(
            "INSERT INTO identity_link_codes (code, user_id, expires_at) "
            "VALUES (?, ?, ?)",
            ("111222", "legacy", 9999999999.0),
        )

        store = IdentityStore(db)
        self.assertEqual(store.get_canonical_id("legacy"), "profile-1")
        identity = store.get_identity("legacy")
        self.assertEqual(identity.channel, "yandex")
        code = store.get_code("111222")
        self.assertEqual(code.canonical_user_id, "legacy")
        self.assertFalse(code.used)

        # Re-initializing on the same DB remains idempotent.
        store_again = IdentityStore(db)
        self.assertEqual(store_again.get_canonical_id("legacy"), "profile-1")
        store_again.link_identity("tg:55", canonical_user_id="profile-1")
        self.assertEqual(store_again.get_canonical_id("tg:55"), "profile-1")


class AdoptDeviceIdTests(unittest.TestCase):
    """A channel starts sending a better id for the same person."""

    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.addCleanup(self.db.close)
        self.store = IdentityStore(self.db)
        self.moved = []
        self.service = LinkService(
            self.store, Settings(), on_linked=lambda *pair: self.moved.append(pair)
        )

    def test_data_moves_once(self):
        self.assertTrue(self.service.adopt("device", "account"))
        self.assertFalse(self.service.adopt("device", "account"))
        self.assertEqual(self.moved, [("device", "account")])
        self.assertEqual(self.service.resolve("device"), "account")

    def test_a_telegram_link_to_the_device_follows(self):
        self.store.link_identity("device", canonical_user_id="device")
        self.store.link_identity("tg:1", canonical_user_id="device")
        self.service.adopt("device", "account")
        self.assertEqual(self.service.resolve("tg:1"), "account")

    def test_a_device_already_linked_brings_the_account_along(self):
        self.store.link_identity("device", canonical_user_id="tg:1")
        self.assertTrue(self.service.adopt("device", "account"))
        self.assertEqual(self.service.resolve("account"), "tg:1")
        self.assertEqual(self.moved, [])

    def test_a_second_speaker_joins_the_same_account(self):
        self.service.adopt("speaker", "account")
        self.service.adopt("phone", "account")
        self.assertEqual(self.service.resolve("phone"), "account")


class LinkServiceTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.addCleanup(self.db.close)
        self.store = IdentityStore(self.db)
        self.settings = Settings()
        self.clock = [1_700_000_000.0]
        self.service = LinkService(
            self.store,
            self.settings,
            now_fn=lambda: self.clock[0],
            rng=random.Random(1234),
        )

    def _create_code(self, user_id):
        code = self.service.create_code(user_id)
        self.assertRegex(code, r"^\d{6}$")
        return code

    def test_create_link_and_canonical_mapping(self):
        code = self._create_code("yandex-1")
        result = self.service.link_identity("tg:100", code)
        self.assertTrue(result.ok)
        self.assertEqual(result.status, STATUS_LINKED)
        self.assertEqual(result.canonical_id, "yandex-1")

        self.assertEqual(self.service.resolve("tg:100"), "yandex-1")
        self.assertEqual(
            self.service.resolve_canonical_id("yandex-1"), "yandex-1"
        )
        self.assertEqual(
            self.service.canonical_user_id("100", "telegram"), "yandex-1"
        )

        profile = self.service.resolve_profile("tg:100")
        self.assertEqual(profile.canonical_id, "yandex-1")
        self.assertTrue(profile.linked)
        self.assertEqual(profile.linked_channels, ("telegram", "yandex"))
        self.assertIn("Профиль привязан", self.service.describe("tg:100"))

    def test_creator_identity_becomes_canonical_when_telegram_starts(self):
        code = self._create_code("tg:300")
        result = self.service.link_identity("yandex-300", code)
        self.assertTrue(result.ok)
        self.assertEqual(result.canonical_id, "tg:300")
        self.assertEqual(self.service.resolve("yandex-300"), "tg:300")
        self.assertEqual(self.service.resolve("tg:300"), "tg:300")

    def test_code_expiration(self):
        code = self._create_code("yandex-2")
        self.clock[0] += 601.0
        result = self.service.link_identity("tg:200", code)
        self.assertFalse(result.ok)
        self.assertEqual(result.status, STATUS_EXPIRED)
        self.assertEqual(self.service.resolve("tg:200"), "tg:200")

    def test_ttl_can_be_configured(self):
        settings = Settings(identity_link_ttl_seconds=30)
        service = LinkService(
            self.store,
            settings,
            now_fn=lambda: self.clock[0],
            rng=random.Random(9),
        )
        self.assertEqual(service.code_ttl, 30.0)
        code = service.create_code("yandex-ttl")
        self.clock[0] += 31.0
        result = service.link_identity("tg:201", code)
        self.assertEqual(result.status, STATUS_EXPIRED)

        legacy_settings = SimpleNamespace(identity_code_ttl_sec=5)
        legacy = LinkService(
            self.store,
            legacy_settings,
            now_fn=lambda: self.clock[0],
            rng=random.Random(10),
        )
        self.assertEqual(legacy.code_ttl, 5.0)

    def test_disabled_service_does_not_link(self):
        settings = Settings(identity_enabled=False)
        service = LinkService(
            self.store,
            settings,
            now_fn=lambda: self.clock[0],
            rng=random.Random(11),
        )
        self.assertFalse(service.enabled)
        self.assertEqual(service.create_code("yandex-off"), "")
        self.assertEqual(self.store.all_identities(), [])
        self.assertEqual(service.resolve("tg:202"), "tg:202")
        result = service.link_identity("tg:202", "123456")
        self.assertFalse(result.ok)
        self.assertEqual(result.status, STATUS_INVALID)
        self.assertIsNone(service.handle("Код привязки", "", "tg:202"))
        self.assertFalse(service.unlink("tg:202"))
        self.assertEqual(service.unlink_all("tg:202"), 0)
        self.assertIsNone(self.store.get_code("123456"))

    def test_reuse_is_rejected(self):
        code = self._create_code("yandex-3")
        first = self.service.link_identity("tg:300", code)
        self.assertTrue(first.ok)
        reused = self.service.verify_code("tg:301", code)
        self.assertFalse(reused.ok)
        self.assertEqual(reused.status, STATUS_USED)
        self.assertEqual(self.service.resolve("tg:301"), "tg:301")

    def test_new_code_invalidates_previous_unused_code(self):
        first = self._create_code("yandex-4")
        second = self._create_code("yandex-4")
        self.assertNotEqual(first, second)
        old_result = self.service.link_identity("tg:400", first)
        self.assertFalse(old_result.ok)
        self.assertEqual(old_result.status, STATUS_INVALID)
        ok_result = self.service.link_identity("tg:400", second)
        self.assertTrue(ok_result.ok)

    def test_invalid_format_and_missing_code(self):
        self.assertEqual(
            self.service.link_identity("tg:5", "abc").status, STATUS_INVALID
        )
        self.assertEqual(
            self.service.link_identity("tg:5", "000000").status, STATUS_INVALID
        )

    def test_same_identity_channel_rejected(self):
        code = self._create_code("yandex-6")
        result = self.service.link_identity("yandex-6", code)
        self.assertFalse(result.ok)
        self.assertEqual(result.status, STATUS_SAME_IDENTITY)
        # The code stays unused after a rejected attempt from the same channel.
        ok = self.service.link_identity("tg:600", code)
        self.assertTrue(ok.ok)

    def test_conflict_does_not_repoint_existing_profile(self):
        first = self._create_code("yandex-7")
        self.assertTrue(self.service.link_identity("tg:700", first).ok)
        second = self._create_code("yandex-8")
        result = self.service.link_identity("tg:700", second)
        self.assertFalse(result.ok)
        self.assertEqual(result.status, STATUS_CONFLICT)
        self.assertEqual(self.service.resolve("tg:700"), "yandex-7")

    def test_unlink_keeps_other_profile_and_data(self):
        code = self._create_code("yandex-9")
        self.assertTrue(self.service.link_identity("tg:900", code).ok)
        self.assertTrue(self.service.unlink("tg:900"))
        self.assertEqual(self.service.resolve("tg:900"), "tg:900")
        self.assertEqual(self.service.resolve("yandex-9"), "yandex-9")
        self.assertFalse(self.service.unlink("tg:900"))

        # unlink_all detaches every identity from a canonical profile.
        code2 = self._create_code("yandex-10")
        self.assertTrue(self.service.link_identity("tg:1000", code2).ok)
        self.assertEqual(self.service.unlink_all("yandex-10"), 2)
        self.assertEqual(self.service.resolve("tg:1000"), "tg:1000")

    def test_unlink_from_canonical_side_detaches_all_channels(self):
        code = self._create_code("yandex-12")
        self.assertTrue(self.service.link_identity("tg:1200", code).ok)
        self.assertEqual(self.service.resolve("tg:1200"), "yandex-12")
        self.assertTrue(self.service.unlink("yandex-12"))
        self.assertEqual(self.service.resolve("yandex-12"), "yandex-12")
        self.assertEqual(self.service.resolve("tg:1200"), "tg:1200")
        self.assertFalse(self.service.resolve_profile("tg:1200").linked)

    def test_russian_handle_commands(self):
        create_reply = self.service.handle(
            "Код привязки", "код привязки", "yandex-11"
        )
        self.assertIsInstance(create_reply, SpokenReply)
        self.assertIn("Код привязки", create_reply.text)
        code = re.search(r"\d{6}", create_reply.text).group(0)

        link_reply = self.service.handle(
            f"Привязать {code}", f"привязать {code}", "tg:1100"
        )
        self.assertIsInstance(link_reply, SpokenReply)
        self.assertIn("привязан", link_reply.text.lower())
        self.assertEqual(self.service.resolve("tg:1100"), "yandex-11")

        profile_reply = self.service.handle(
            "мой профиль", "мой профиль", "tg:1100"
        )
        self.assertIn("Профиль привязан", profile_reply.text)

        unlink_reply = self.service.handle(
            "Отвязать профиль", "отвязать профиль", "tg:1100"
        )
        self.assertIn("отвязан", unlink_reply.text.lower())
        self.assertEqual(self.service.resolve("tg:1100"), "tg:1100")

        self.assertIsNone(
            self.service.handle("привет", "привет", "tg:1100")
        )


if __name__ == "__main__":
    unittest.main()
