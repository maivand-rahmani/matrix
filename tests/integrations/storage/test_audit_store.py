import json
import unittest

from matrix_alice.integrations.storage.audit_store import AuditStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase


class AuditStoreTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.store = AuditStore(self.db)

    def tearDown(self):
        self.db.close()

    def test_add_recent_and_get(self):
        first = self.store.add(
            "agent.command",
            ts=100.0,
            user_id="u1",
            channel="yandex",
            risk="risky",
            decision="confirmed",
            detail="ls",
            summary="list files",
            trace_id="trace-1",
        )
        second = self.store.add(
            "webhook.debug",
            ts=200.0,
            user_id="u2",
            channel="telegram",
            risk="",
            decision="denied",
            detail="",
            summary="denied",
            trace_id="trace-2",
        )
        self.assertGreater(second, first)

        rows = self.store.recent(10)
        self.assertEqual([row["id"] for row in rows], [second, first])
        self.assertEqual(rows[0]["action"], "webhook.debug")
        self.assertEqual(rows[0]["decision"], "denied")
        self.assertEqual(rows[0]["trace_id"], "trace-2")
        self.assertEqual(rows[1]["detail"], "ls")
        self.assertEqual(rows[1]["ts"], 100.0)

        fetched = self.store.get(first)
        self.assertEqual(fetched["summary"], "list files")
        self.assertIsNone(self.store.get(9999))
        self.assertEqual(self.store.recent(0), [])

    def test_list_filters_count_and_pagination(self):
        self.store.add(
            "risk.action",
            ts=100.0,
            user_id="u1",
            channel="yandex",
            risk="deletion",
            decision="confirmed",
            summary="a",
        )
        self.store.add(
            "risk.action",
            ts=200.0,
            user_id="u1",
            channel="telegram",
            risk="deletion",
            decision="rejected",
            summary="b",
        )
        self.store.add(
            "debug.block",
            ts=300.0,
            user_id="u2",
            channel="yandex",
            risk="security",
            decision="blocked",
            summary="c",
        )

        self.assertEqual(len(self.store.list()), 3)
        self.assertEqual(
            [r["summary"] for r in self.store.list(user_id="u1")],
            ["b", "a"],
        )
        self.assertEqual(
            [r["summary"] for r in self.store.list(decision="blocked")],
            ["c"],
        )
        self.assertEqual(
            [r["summary"] for r in self.store.list(action="risk.action")],
            ["b", "a"],
        )
        self.assertEqual(
            [r["summary"] for r in self.store.list(risk="deletion")],
            ["b", "a"],
        )
        self.assertEqual(
            [r["summary"] for r in self.store.list(channel="yandex")],
            ["c", "a"],
        )
        self.assertEqual(
            [r["summary"] for r in self.store.list(since=150.0, until=300.0)],
            ["c", "b"],
        )
        self.assertEqual(
            [r["summary"] for r in self.store.list(order="asc")],
            ["a", "b", "c"],
        )
        self.assertEqual(
            [r["summary"] for r in self.store.list(limit=1, offset=1)],
            ["b"],
        )

        self.assertEqual(self.store.count(), 3)
        self.assertEqual(self.store.count(user_id="u1"), 2)
        self.assertEqual(self.store.count(decision="blocked"), 1)
        self.assertEqual(self.store.count(since=250.0), 1)
        self.assertEqual(self.store.count(user_id="missing"), 0)

    def test_detail_json_redaction_and_truncation(self):
        self.store.add(
            "risk.action",
            detail={"password": "hunter2", "command": "cat .env"},
            summary="Authorization: Bearer secret-token",
        )
        row = self.store.recent(1)[0]
        self.assertNotIn("hunter2", row["detail"])
        parsed = json.loads(row["detail"])
        self.assertEqual(parsed["password"], "[REDACTED]")
        self.assertEqual(parsed["command"], "cat .env")
        self.assertNotIn("secret-token", row["summary"])
        self.assertIn("[REDACTED]", row["summary"])

        self.store.add(
            "risk.action",
            detail="TOKEN=abc123",
            max_detail_chars=5,
        )
        row = self.store.recent(1)[0]
        self.assertEqual(len(row["detail"]), 5)
        self.assertEqual(row["detail"], "TOKEN")

        self.store.add(
            "risk.action",
            detail="TOKEN=abc123",
            redact=False,
        )
        row = self.store.recent(1)[0]
        self.assertEqual(row["detail"], "TOKEN=abc123")

    def test_purge_before_and_retention(self):
        self.store.add("a", ts=100.0)
        self.store.add("b", ts=500.0)
        self.store.add("c", ts=1000.0)

        self.assertEqual(self.store.purge_before(600.0), 2)
        self.assertEqual(self.store.count(), 1)
        self.assertEqual(self.store.recent(1)[0]["action"], "c")

        self.assertEqual(self.store.purge_older_than(0), 0)
        self.assertEqual(self.store.purge_older_than(100, now=1050.0), 0)
        self.assertEqual(self.store.purge_older_than(100, now=1200.0), 1)
        self.assertEqual(self.store.count(), 0)

        self.store.add("old", ts=1000.0)
        self.assertEqual(
            self.store.purge_older_than_days(1, now=1000.0 + 86400.0), 0
        )
        self.assertEqual(
            self.store.purge_older_than_days(1, now=1000.0 + 86401.0), 1
        )

    def test_safe_migration_from_old_schema_preserves_rows(self):
        db = SqliteDatabase(":memory:")
        try:
            db.executescript(
                """
                CREATE TABLE audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    action TEXT NOT NULL DEFAULT ''
                );
                INSERT INTO audit_events (ts, action) VALUES (10.0, 'old');
                """
            )
            store = AuditStore(db)
            migrated = store.get(1)
            self.assertIsNotNone(migrated)
            self.assertEqual(migrated["action"], "old")
            self.assertEqual(migrated["user_id"], "")
            self.assertEqual(migrated["detail"], "")
            self.assertEqual(migrated["trace_id"], "")

            new_id = store.add(
                "new.event",
                user_id="u1",
                decision="denied",
                summary="new",
            )
            self.assertGreater(new_id, 1)
            self.assertEqual(store.count(), 2)
            self.assertEqual(store.list(user_id="u1")[0]["summary"], "new")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
