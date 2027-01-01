import os
import tempfile
import unittest

from matrix_alice.integrations.storage.memory_store import MemoryStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase

OLD_SCHEMA = """
CREATE TABLE memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'fact',
    content TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE(user_id, kind, content)
);
CREATE TABLE transcript (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    transport TEXT NOT NULL DEFAULT 'yandex',
    ts REAL NOT NULL
);
CREATE TABLE summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""


class MemoryMigrationTests(unittest.TestCase):
    def test_old_schema_is_migrated_safely(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "old.sqlite3")
        db = SqliteDatabase(path)
        db.executescript(OLD_SCHEMA)
        db.execute(
            "INSERT INTO memories (user_id, kind, content, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("u1", "fact", "Старый факт", 100.0, 100.0),
        )
        db.execute(
            "INSERT INTO summaries (user_id, content, created_at) "
            "VALUES (?, ?, ?)",
            ("u1", "Старый итог", 150.0),
        )
        db.close()

        reopened = SqliteDatabase(path)
        self.addCleanup(reopened.close)
        store = MemoryStore(reopened)
        facts = store.list_facts("u1")
        self.assertEqual(len(facts), 1)
        fact = facts[0]
        self.assertEqual(fact["content"], "Старый факт")
        self.assertEqual(fact["importance"], 1.0)
        self.assertIsNone(fact["expires_at"])
        self.assertEqual(fact["last_used_at"], 0.0)
        self.assertEqual(fact["use_count"], 0)
        self.assertEqual(fact["source"], "")
        # Duplicate detection still uses the original unique constraint.
        self.assertEqual(store.add_fact("u1", "Старый факт"), 0)
        self.assertGreater(
            store.add_fact(
                "u1",
                "Новый факт",
                importance=2.0,
                expires_at="2099-01-01T00:00:00+00:00",
                source="test",
            ),
            0,
        )

        summaries = store.list_summaries("u1")
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]["content"], "Старый итог")
        self.assertEqual(summaries[0]["from_transcript_id"], 0)
        self.assertEqual(summaries[0]["to_transcript_id"], 0)
        self.assertEqual(summaries[0]["message_count"], 0)
        self.assertGreater(
            store.add_summary(
                "u1",
                "Новый итог",
                from_transcript_id=1,
                to_transcript_id=4,
                message_count=4,
            ),
            0,
        )
        # Re-open again: migration must be idempotent.
        third = SqliteDatabase(path)
        self.addCleanup(third.close)
        store3 = MemoryStore(third)
        self.assertEqual(len(store3.list_facts("u1")), 2)
        self.assertEqual(len(store3.list_summaries("u1")), 2)


class MemoryFactLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.store = MemoryStore(self.db)

    def tearDown(self):
        self.db.close()

    def test_fact_fields_update_expire_search_and_usage(self):
        fact_id = self.store.add_fact(
            "u1",
            "Любит чай",
            importance=2.5,
            expires_at="2099-01-01T00:00:00+00:00",
            source="manual",
        )
        self.assertGreater(fact_id, 0)
        fact = self.store.get_fact(fact_id)
        self.assertEqual(fact["importance"], 2.5)
        self.assertEqual(fact["expires_at"], "2099-01-01T00:00:00+00:00")
        self.assertEqual(fact["source"], "manual")

        self.assertTrue(
            self.store.update_fact(
                fact_id,
                importance=4.0,
                expires_at="2000-01-01T00:00:00+00:00",
                source="edited",
            )
        )
        updated = self.store.get_fact(fact_id)
        self.assertEqual(updated["importance"], 4.0)
        self.assertEqual(updated["expires_at"], "2000-01-01T00:00:00+00:00")
        self.assertEqual(updated["source"], "edited")

        # Expired facts disappear from active listings but remain inspectable.
        self.assertEqual(self.store.list_facts("u1"), [])
        self.assertEqual(self.store.count_facts("u1"), 0)
        self.assertEqual(len(self.store.list_facts("u1", include_expired=True)), 1)
        self.assertEqual(self.store.count_facts("u1", include_expired=True), 1)
        self.assertEqual(self.store.search_facts("u1", "чай"), [])

        # Clearing expiry makes it active again.
        self.assertTrue(self.store.update_fact(fact_id, expires_at=None))
        self.assertEqual(len(self.store.list_facts("u1")), 1)

        # Usage tracking.
        self.assertTrue(self.store.touch_fact(fact_id, used_at=1234.0))
        touched = self.store.get_fact(fact_id)
        self.assertEqual(touched["use_count"], 1)
        self.assertEqual(touched["last_used_at"], 1234.0)
        self.assertFalse(self.store.touch_fact(99999))

        other = self.store.add_fact("u1", "Любит кофе")
        self.assertEqual(
            self.store.use_facts([fact_id, other, fact_id, 0], used_at=2345.0),
            2,
        )
        self.assertEqual(self.store.get_fact(fact_id)["use_count"], 2)
        self.assertEqual(self.store.get_fact(other)["use_count"], 1)
        self.assertEqual(self.store.use_facts([]), 0)

        self.assertTrue(self.store.update_fact(fact_id, expires_at="2000-01-01"))
        self.assertEqual(self.store.expire_facts("u1"), 1)
        self.assertIsNone(self.store.get_fact(fact_id))
        self.assertIsNotNone(self.store.get_fact(other))

    def test_search_facts_ranks_relevant_and_isolates_users(self):
        old = self.store.add_fact("u1", "Любит чай")
        self.store.add_fact("u1", "Живёт в Москве")
        self.store.add_fact("u1", "Любит кофе")
        self.store.add_fact("u2", "Москва чужого")
        self.db.execute(
            "UPDATE memories SET created_at = ? WHERE id = ?",
            (100.0, old),
        )

        found = self.store.search_facts("u1", "Москва", limit=5)
        self.assertEqual([item["content"] for item in found], ["Живёт в Москве"])
        found_coffee = self.store.search_facts("u1", "кофе")
        self.assertEqual([item["content"] for item in found_coffee], ["Любит кофе"])
        self.assertEqual(self.store.search_facts("u1", ""), [])
        self.assertEqual(self.store.search_facts("u1", "Москва", limit=0), [])

    def test_update_fact_noop_and_clear_facts(self):
        fact_id = self.store.add_fact("u1", "Факт")
        self.assertFalse(self.store.update_fact(fact_id))
        self.assertFalse(self.store.update_fact(99999, importance=2.0))
        self.assertIsNone(self.store.clear_facts("u1"))
        self.assertIsNone(self.store.get_fact(fact_id))


class MemorySummaryAndTranscriptLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.store = MemoryStore(self.db)

    def tearDown(self):
        self.db.close()

    def test_summary_coverage_and_range_fields(self):
        for index in range(4):
            self.store.add_transcript("u1", "user", f"реплика {index}")
        self.store.add_summary(
            "u1",
            "Первый итог",
            from_transcript_id=1,
            to_transcript_id=2,
            message_count=2,
        )
        self.store.add_summary(
            "u1",
            "Второй итог",
            from_transcript_id=3,
            to_transcript_id=4,
            message_count=2,
        )
        self.store.add_summary("u2", "Чужой итог", 1, 1, 1)

        coverage = self.store.get_summary_coverage("u1")
        self.assertEqual(coverage["last_transcript_id"], 4)
        self.assertEqual(coverage["to_transcript_id"], 4)
        self.assertEqual(coverage["summaries"], 2)
        self.assertEqual(coverage["message_count"], 4)
        self.assertEqual(self.store.get_summary_coverage("nobody")["summaries"], 0)
        self.assertEqual(
            self.store.count_transcript_after("u1", 4), 0
        )
        self.assertEqual(
            self.store.count_transcript_after("u1", 2), 2
        )
        after = self.store.transcript_after("u1", 2, limit=10)
        self.assertEqual([item["content"] for item in after], ["реплика 2", "реплика 3"])

    def test_prune_transcript_by_count_age_and_delete(self):
        for index in range(5):
            self.store.add_transcript("u1", "user", f"сообщение {index}")
        self.store.add_transcript("u2", "user", "чужое")

        removed = self.store.prune_transcript("u1", max_messages=3)
        self.assertEqual(removed, 2)
        remaining = self.store.recent_transcript("u1", limit=10)
        self.assertEqual(
            [item["content"] for item in remaining],
            ["сообщение 2", "сообщение 3", "сообщение 4"],
        )
        self.assertEqual(self.store.count_transcript("u2"), 1)

        # Global prune obeys each user's cap.
        self.store.prune_transcript(max_messages=1)
        self.assertEqual(self.store.count_transcript("u1"), 1)
        self.assertEqual(self.store.count_transcript("u2"), 1)

        # Age-based prune.
        self.store.add_transcript("u1", "user", "старое")
        old_id = self.store.recent_transcript("u1", limit=1)[0]["id"]
        self.db.execute(
            "UPDATE transcript SET ts = ? WHERE id = ?", (1000.0, old_id)
        )
        removed_age = self.store.prune_transcript(
            "u1", max_age_days=1, now=1000.0 + 2 * 86400
        )
        self.assertEqual(removed_age, 1)
        self.assertEqual(
            [item["content"] for item in self.store.recent_transcript("u1")],
            ["сообщение 4"],
        )

        # Explicit delete by id boundary.
        self.store.add_transcript("u1", "user", "ещё одно")
        entries = self.store.recent_transcript("u1", limit=10)
        second_id = entries[1]["id"]
        self.assertEqual(
            self.store.delete_transcript("u1", before_id=second_id), 1
        )
        self.assertEqual(self.store.count_transcript("u1"), 1)
        self.assertEqual(self.store.delete_transcript("u1"), 1)
        self.assertEqual(self.store.count_transcript("u1"), 0)
        self.assertEqual(self.store.prune_transcript("u1", max_messages=2), 0)

    def test_stats_reports_facts_transcript_summaries_and_coverage(self):
        self.store.add_fact("u1", "Пользователь: имя Иван", kind="profile")
        self.store.add_fact(
            "u1",
            "Старый факт",
            expires_at="2000-01-01T00:00:00+00:00",
        )
        self.store.add_fact("u1", "Любит чай")
        self.store.add_transcript("u1", "user", "Привет")
        self.store.add_transcript("u1", "assistant", "Здравствуйте")
        self.store.add_transcript("u1", "user", "Ещё сообщение")
        self.store.add_summary(
            "u1", "Итог", from_transcript_id=1, to_transcript_id=2, message_count=2
        )
        self.store.add_fact("u2", "Чужой факт")

        stats = self.store.stats("u1")
        self.assertEqual(stats["facts"], 3)
        self.assertEqual(stats["facts_total"], 3)
        self.assertEqual(stats["active_facts"], 2)
        self.assertEqual(stats["expired_facts"], 1)
        self.assertEqual(stats["profile_facts"], 1)
        self.assertEqual(stats["transcript"], 3)
        self.assertEqual(stats["summaries"], 1)
        self.assertEqual(stats["summarized_messages"], 2)
        self.assertEqual(stats["last_summary_transcript_id"], 2)
        self.assertEqual(stats["unsummarized_transcript"], 1)

        global_stats = self.store.stats()
        self.assertEqual(global_stats["facts"], 4)
        self.assertEqual(global_stats["expired_facts"], 1)
        self.assertEqual(global_stats["transcript"], 3)
        self.assertEqual(global_stats["summaries"], 1)


if __name__ == "__main__":
    unittest.main()
