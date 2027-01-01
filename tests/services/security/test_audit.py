import json
import unittest

from matrix_alice.integrations.storage.audit_store import AuditStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.security import AuditService


class AuditServiceTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.store = AuditStore(self.db)
        self.service = AuditService(self.store)

    def tearDown(self):
        self.db.close()

    def test_store_none_is_safe_noop(self):
        service = AuditService(None)
        self.assertFalse(service.enabled)
        self.assertIsNone(service.record("action"))
        self.assertIsNone(service.record_risky_action("rm -rf /"))
        self.assertIsNone(service.record_confirmation("rm", confirmed=True))
        self.assertIsNone(service.record_denial("debug", reason="remote"))
        self.assertIsNone(
            service.record_policy_block("read", policy="agent_policy")
        )
        self.assertEqual(service.query(), [])
        self.assertEqual(service.recent(), [])
        self.assertEqual(service.count(), 0)
        self.assertEqual(service.purge_before(1.0), 0)
        self.assertEqual(service.purge_older_than(60), 0)

    def test_store_failure_is_tolerated(self):
        class BrokenStore:
            def add(self, *args, **kwargs):
                raise RuntimeError("disk full")

            def list(self, *args, **kwargs):
                raise RuntimeError("disk full")

            def recent(self, *args, **kwargs):
                raise RuntimeError("disk full")

            def count(self, *args, **kwargs):
                raise RuntimeError("disk full")

            def purge_before(self, *args, **kwargs):
                raise RuntimeError("disk full")

            def purge_older_than(self, *args, **kwargs):
                raise RuntimeError("disk full")

        service = AuditService(BrokenStore())
        self.assertIsNone(service.record("action"))
        self.assertEqual(service.query(), [])
        self.assertEqual(service.recent(), [])
        self.assertEqual(service.count(), 0)
        self.assertEqual(service.purge_before(1.0), 0)
        self.assertEqual(service.purge_older_than(60), 0)

    def test_record_risky_action_redacts_detail(self):
        event_id = self.service.record_risky_action(
            "system.rm",
            user_id="u1",
            channel="yandex",
            risk="deletion",
            detail="rm -rf /tmp/x TOKEN=abc123",
            summary="destructive command",
            trace_id="trace-42",
        )
        self.assertIsNotNone(event_id)
        row = self.store.get(event_id)
        self.assertEqual(row["action"], "system.rm")
        self.assertEqual(row["user_id"], "u1")
        self.assertEqual(row["channel"], "yandex")
        self.assertEqual(row["risk"], "deletion")
        self.assertEqual(row["decision"], "risky")
        self.assertEqual(row["trace_id"], "trace-42")
        self.assertNotIn("abc123", row["detail"])
        self.assertIn("TOKEN=[REDACTED]", row["detail"])
        self.assertEqual(row["summary"], "destructive command")

    def test_confirmation_helpers(self):
        requested = self.service.record_confirmation(
            "system.rm", detail="rm -rf /tmp/x"
        )
        confirmed = self.service.record_confirmation(
            "system.rm", confirmed=True, summary="user confirmed"
        )
        rejected = self.service.record_confirmation(
            "system.rm", confirmed=False
        )
        rows = {
            row["id"]: row for row in self.store.recent(10)
        }
        self.assertEqual(rows[requested]["decision"], "confirmation_requested")
        self.assertEqual(rows[confirmed]["decision"], "confirmed")
        self.assertEqual(rows[rejected]["decision"], "rejected")

    def test_denial_and_policy_block_helpers(self):
        denied_id = self.service.record_denial(
            "webhook.debug",
            reason="forwarding header present",
            risk="security",
            user_id="u1",
        )
        blocked_id = self.service.record_policy_block(
            "agent.read",
            policy="agent_policy",
            reason="secret path",
            user_id="u2",
            detail={"path": ".env", "token": "abc123"},
        )
        denied = self.store.get(denied_id)
        self.assertEqual(denied["decision"], "denied")
        self.assertEqual(denied["summary"], "forwarding header present")
        self.assertEqual(denied["risk"], "security")

        blocked = self.store.get(blocked_id)
        self.assertEqual(blocked["decision"], "blocked")
        self.assertEqual(blocked["risk"], "agent_policy")
        self.assertEqual(blocked["summary"], "secret path")
        detail = json.loads(blocked["detail"])
        self.assertEqual(detail["policy"], "agent_policy")
        self.assertEqual(detail["reason"], "secret path")
        self.assertEqual(detail["token"], "[REDACTED]")

    def test_query_recent_and_count(self):
        self.service.record(
            "risk.action",
            user_id="u1",
            decision="confirmed",
            ts=100.0,
        )
        self.service.record(
            "risk.action",
            user_id="u1",
            decision="rejected",
            ts=200.0,
        )
        self.service.record(
            "debug.block",
            user_id="u2",
            decision="blocked",
            ts=300.0,
        )
        self.assertEqual(
            [r["decision"] for r in self.service.query(user_id="u1")],
            ["rejected", "confirmed"],
        )
        self.assertEqual(
            self.service.query(action="debug.block")[0]["decision"],
            "blocked",
        )
        self.assertEqual(len(self.service.recent(2)), 2)
        self.assertEqual(self.service.count(), 3)
        self.assertEqual(self.service.count(decision="blocked"), 1)

    def test_redaction_can_be_disabled(self):
        service = AuditService(self.store, redact=False)
        service.record("test", detail="TOKEN=abc123")
        row = self.service.recent(1)[0]
        self.assertEqual(row["detail"], "TOKEN=abc123")

    def test_purge_before_accepts_maintenance_keyword_aliases(self):
        self.service.record("old.event", ts=100.0)
        self.service.record("new.event", ts=200.0)
        self.assertEqual(
            self.service.purge_before(before=150.0, cutoff=150.0, now=999.0),
            1,
        )
        self.assertEqual(self.service.count(), 1)
        self.assertEqual(self.service.recent(10)[0]["action"], "new.event")


if __name__ == "__main__":
    unittest.main()
