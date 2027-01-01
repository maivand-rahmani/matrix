import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import unittest

from matrix_alice.integrations.storage.miniapp_run_store import (
    MiniAppRunStore,
)
from matrix_alice.integrations.storage.sqlite import SqliteDatabase

OWNER = "owner-1"


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class MiniAppRunStoreTests(unittest.TestCase):
    def test_schema_is_idempotent_and_additive(self):
        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        db.executescript(
            "CREATE TABLE existing_data (value INTEGER); "
            "INSERT INTO existing_data VALUES (42);"
        )
        clock = FakeClock(100.0)
        store = MiniAppRunStore(db, clock=clock, ttl_seconds=300)
        again = MiniAppRunStore(db, clock=clock, ttl_seconds=300)

        table = db.query_one(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name = 'miniapp_run_requests'"
        )
        self.assertIsNotNone(table)
        index = db.query_one(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'index' AND tbl_name = 'miniapp_run_requests' "
            "AND name = 'idx_miniapp_run_requests_owner'"
        )
        self.assertIsNotNone(index)
        existing = db.query_one("SELECT value FROM existing_data")
        self.assertEqual(existing["value"], 42)

        token = store.create(OWNER, {"task": "status"})
        self.assertEqual(again.inspect(token, OWNER)["payload"], {"task": "status"})

    def test_create_stores_digest_canonical_payload_and_inspect(self):
        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        clock = FakeClock(1000.0)
        store = MiniAppRunStore(db, clock=clock, ttl_seconds=300)
        payload = {
            "z": [2, 1],
            "a": {"b": "тест", "a": 1},
            "n": None,
        }
        token = store.create(OWNER, payload, reason="risk: runs a task")
        self.assertIsInstance(token, str)
        self.assertRegex(token, r"^[A-Za-z0-9_-]+$")
        second = store.create(OWNER, {"other": True})
        self.assertNotEqual(token, second)

        row = db.query_one("SELECT * FROM miniapp_run_requests "
                           "WHERE token_hash = ?",
                           (hashlib.sha256(token.encode("utf-8")).hexdigest(),))
        self.assertIsNotNone(row)
        self.assertEqual(
            row["token_hash"],
            hashlib.sha256(token.encode("utf-8")).hexdigest(),
        )
        self.assertNotEqual(row["token_hash"], token)
        self.assertNotIn(token, json.dumps(dict(row), default=str))
        expected_json = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        self.assertEqual(row["payload"], expected_json)

        record = store.inspect(token, OWNER)
        self.assertIsNotNone(record)
        self.assertEqual(record["payload"], payload)
        self.assertEqual(record["reason"], "risk: runs a task")
        self.assertEqual(record["state"], "pending")
        self.assertIsNone(record["job_id"])
        self.assertEqual(record["created_at"], 1000.0)
        self.assertEqual(record["expires_at"], 1300.0)
        self.assertNotIn("token_hash", record)
        self.assertNotIn(token, repr(record))
        self.assertEqual(record["owner_id"], OWNER)

        payload["a"]["a"] = 999
        payload["new"] = "mutated"
        record["payload"]["z"].append(3)
        fresh = store.inspect(token, OWNER)
        self.assertEqual(
            fresh["payload"],
            {"z": [2, 1], "a": {"b": "тест", "a": 1}, "n": None},
        )

    def test_owner_isolation_inspect_claim_and_marks(self):
        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        store = MiniAppRunStore(db, clock=FakeClock(100.0), ttl_seconds=300)
        token_a = store.create("owner-a", {"secret": "a"})
        token_b = store.create("owner-b", {"secret": "b"})

        self.assertIsNone(store.inspect(token_a, "owner-b"))
        self.assertIsNone(store.inspect(token_a, ""))
        self.assertIsNone(store.inspect(token_a, None))
        self.assertIsNone(store.inspect("unknown", "owner-a"))
        self.assertIsNone(store.inspect("", "owner-a"))
        self.assertIsNone(store.inspect(None, "owner-a"))

        outcome, record = store.claim(token_a, "owner-b")
        self.assertEqual((outcome, record), ("missing", None))
        self.assertFalse(store.mark_started(token_a, "owner-b", 1))
        self.assertFalse(store.mark_failed(token_a, "owner-b"))
        self.assertEqual(store.inspect(token_a, "owner-a")["state"], "pending")

        outcome, record = store.claim(token_a, "owner-a")
        self.assertEqual(outcome, "claimed")
        self.assertEqual(record["payload"], {"secret": "a"})
        self.assertNotIn("owner-b", repr(record))
        outcome, record = store.claim(token_b, "owner-b")
        self.assertEqual(outcome, "claimed")
        self.assertEqual(record["payload"], {"secret": "b"})

    def test_ttl_clock_expiry_only_affects_pending(self):
        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        clock = FakeClock(100.0)
        store = MiniAppRunStore(db, clock=clock, ttl_seconds=300)

        pending_token = store.create(OWNER, {"kind": "pending"})
        clock.now = 400.0  # exactly expires_at
        outcome, record = store.claim(pending_token, OWNER)
        self.assertEqual(outcome, "expired")
        self.assertEqual(record["state"], "pending")
        self.assertEqual(record["expires_at"], 400.0)
        self.assertFalse(store.mark_failed(pending_token, OWNER))
        self.assertFalse(store.mark_started(pending_token, OWNER, 7))
        self.assertEqual(
            store.inspect(pending_token, OWNER)["state"], "pending"
        )
        outcome, _ = store.claim(pending_token, OWNER)
        self.assertEqual(outcome, "expired")

        clock.now = 100.0
        starting_token = store.create(OWNER, {"kind": "starting"})
        clock.now = 399.999
        outcome, _ = store.claim(starting_token, OWNER)
        self.assertEqual(outcome, "claimed")
        clock.now = 10_000.0
        outcome, record = store.claim(starting_token, OWNER)
        self.assertEqual(outcome, "in_progress")
        self.assertEqual(record["state"], "starting")
        self.assertTrue(store.mark_started(starting_token, OWNER, 9))
        outcome, record = store.claim(starting_token, OWNER)
        self.assertEqual(outcome, "started")
        self.assertEqual(record["job_id"], 9)

        clock.now = 100.0
        failed_token = store.create(OWNER, {"kind": "failed"})
        clock.now = 120.0
        outcome, _ = store.claim(failed_token, OWNER)
        self.assertEqual(outcome, "claimed")
        self.assertTrue(store.mark_failed(failed_token, OWNER))
        clock.now = 100_000.0
        outcome, record = store.claim(failed_token, OWNER)
        self.assertEqual(outcome, "failed")
        self.assertEqual(record["state"], "failed")

    def test_claim_lifecycle_in_progress_and_started_replay(self):
        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        clock = FakeClock(100.0)
        store = MiniAppRunStore(db, clock=clock, ttl_seconds=300)
        token = store.create(OWNER, {"task": "build"})

        outcome, record = store.claim(token, OWNER)
        self.assertEqual(outcome, "claimed")
        self.assertEqual(record["state"], "starting")
        self.assertIsNone(record["job_id"])
        self.assertNotIn("token_hash", record)
        self.assertNotIn(token, repr(record))

        outcome, record = store.claim(token, OWNER)
        self.assertEqual(outcome, "in_progress")
        self.assertEqual(record["state"], "starting")
        self.assertIsNone(record["job_id"])

        self.assertTrue(store.mark_started(token, OWNER, 42))
        outcome, record = store.claim(token, OWNER)
        self.assertEqual(outcome, "started")
        self.assertEqual(record["state"], "started")
        self.assertEqual(record["job_id"], 42)

        self.assertTrue(store.mark_started(token, OWNER, 42))
        self.assertFalse(store.mark_started(token, OWNER, 43))
        outcome, record = store.claim(token, OWNER)
        self.assertEqual(outcome, "started")
        self.assertEqual(record["job_id"], 42)

        self.assertFalse(store.mark_started(token, "other-owner", 42))
        self.assertEqual(
            store.claim(token, "other-owner"), ("missing", None)
        )
        reopened = MiniAppRunStore(db, clock=clock, ttl_seconds=300)
        outcome, record = reopened.claim(token, OWNER)
        self.assertEqual(outcome, "started")
        self.assertEqual(record["job_id"], 42)
        self.assertTrue(reopened.mark_started(token, OWNER, 42))

    def test_mark_started_rules_and_input_validation(self):
        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        store = MiniAppRunStore(db, clock=FakeClock(100.0), ttl_seconds=300)
        token = store.create(OWNER, {"task": "x"})

        self.assertFalse(store.mark_started(token, OWNER, 5))
        self.assertFalse(store.mark_started("missing-token", OWNER, 5))
        self.assertFalse(store.mark_started(None, OWNER, 5))
        self.assertFalse(store.mark_started(token, "", 5))
        self.assertEqual(store.inspect(token, OWNER)["state"], "pending")

        self.assertEqual(store.claim(token, OWNER)[0], "claimed")
        for bad in (0, -1, True, False, "5", None, 1.5):
            with self.subTest(job_id=bad):
                with self.assertRaises(ValueError):
                    store.mark_started(token, OWNER, bad)
        self.assertEqual(store.inspect(token, OWNER)["state"], "starting")

        self.assertTrue(store.mark_started(token, OWNER, 5))
        self.assertFalse(store.mark_started(token, OWNER, 6))
        self.assertEqual(store.inspect(token, OWNER)["state"], "started")
        self.assertEqual(store.inspect(token, OWNER)["job_id"], 5)

    def test_find_by_job_is_owner_scoped_and_reads_back_record(self):
        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        store = MiniAppRunStore(db, clock=FakeClock(100.0), ttl_seconds=300)
        token = store.create("owner-a", {"task": "build"})
        self.assertEqual(store.claim(token, "owner-a")[0], "claimed")
        self.assertTrue(store.mark_started(token, "owner-a", 11))
        token_b = store.create("owner-b", {"task": "other"})
        self.assertEqual(store.claim(token_b, "owner-b")[0], "claimed")
        self.assertTrue(store.mark_started(token_b, "owner-b", 22))

        record = store.find_by_job("owner-a", 11)
        self.assertEqual(record["owner_id"], "owner-a")
        self.assertEqual(record["payload"], {"task": "build"})
        self.assertEqual(record["job_id"], 11)
        self.assertEqual(record["state"], "started")
        self.assertNotIn("token_hash", record)
        self.assertIsNone(store.find_by_job("owner-b", 11))
        self.assertIsNone(store.find_by_job("owner-a", 22))
        self.assertIsNone(store.find_by_job("owner-a", 999))
        for bad in (None, "", 0, -1, True, False, "11", 1.5):
            with self.subTest(job_id=bad):
                self.assertIsNone(store.find_by_job("owner-a", bad))
        for bad_owner in ("", "   ", None, 5, True):
            with self.subTest(owner=bad_owner):
                with self.assertRaises(ValueError):
                    store.find_by_job(bad_owner, 11)

    def test_mark_failed_rules_and_idempotence(self):
        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        store = MiniAppRunStore(db, clock=FakeClock(100.0), ttl_seconds=300)

        pending_token = store.create(OWNER, {"task": "pending"})
        self.assertFalse(store.mark_failed(pending_token, OWNER))
        self.assertEqual(
            store.inspect(pending_token, OWNER)["state"], "pending"
        )
        self.assertEqual(store.claim(pending_token, OWNER)[0], "claimed")

        token = store.create(OWNER, {"task": "fail"})
        self.assertEqual(store.claim(token, OWNER)[0], "claimed")
        self.assertFalse(store.mark_failed(token, "other-owner"))
        self.assertTrue(store.mark_failed(token, OWNER))
        self.assertTrue(store.mark_failed(token, OWNER))
        self.assertFalse(store.mark_started(token, OWNER, 7))
        outcome, record = store.claim(token, OWNER)
        self.assertEqual(outcome, "failed")
        self.assertEqual(record["state"], "failed")
        self.assertIsNone(record["job_id"])

        started_token = store.create(OWNER, {"task": "start"})
        self.assertEqual(store.claim(started_token, OWNER)[0], "claimed")
        self.assertTrue(store.mark_started(started_token, OWNER, 77))
        self.assertFalse(store.mark_failed(started_token, OWNER))
        outcome, record = store.claim(started_token, OWNER)
        self.assertEqual(outcome, "started")
        self.assertEqual(record["job_id"], 77)

        for token_bad, owner_bad in (
            (None, OWNER),
            ("", OWNER),
            ("unknown", OWNER),
            (token, ""),
        ):
            with self.subTest(token=token_bad, owner=owner_bad):
                self.assertFalse(store.mark_failed(token_bad, owner_bad))

    def test_invalidate_pending_rules_and_atomic_transition(self):
        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        clock = FakeClock(100.0)
        store = MiniAppRunStore(db, clock=clock, ttl_seconds=300)

        for token_bad, owner_bad in (
            (None, OWNER),
            ("", OWNER),
            ("unknown", OWNER),
        ):
            with self.subTest(token=token_bad, owner=owner_bad):
                self.assertEqual(
                    store.invalidate_pending(token_bad, owner_bad),
                    ("missing", None),
                )

        token = store.create(OWNER, {"task": "changed"})
        self.assertEqual(
            store.invalidate_pending(token, "other-owner"), ("missing", None)
        )
        self.assertEqual(store.inspect(token, OWNER)["state"], "pending")
        outcome, record = store.invalidate_pending(token, OWNER)
        self.assertEqual(outcome, "invalidated")
        self.assertEqual(record["state"], "failed")
        self.assertIsNone(record["job_id"])
        self.assertNotIn(token, repr(record))
        self.assertEqual(
            store.inspect(token, OWNER)["state"], "failed"
        )
        self.assertEqual(store.claim(token, OWNER)[0], "failed")
        self.assertEqual(
            store.invalidate_pending(token, OWNER)[0], "failed"
        )

        expired = store.create(OWNER, {"task": "expired"})
        clock.now = 400.0
        outcome, record = store.invalidate_pending(expired, OWNER)
        self.assertEqual(outcome, "expired")
        self.assertEqual(record["state"], "pending")
        self.assertEqual(
            store.inspect(expired, OWNER)["state"], "pending"
        )

        clock.now = 100.0
        starting = store.create(OWNER, {"task": "starting"})
        self.assertEqual(store.claim(starting, OWNER)[0], "claimed")
        outcome, record = store.invalidate_pending(starting, OWNER)
        self.assertEqual(outcome, "in_progress")
        self.assertEqual(record["state"], "starting")
        self.assertEqual(
            store.inspect(starting, OWNER)["state"], "starting"
        )

        started = store.create(OWNER, {"task": "started"})
        self.assertEqual(store.claim(started, OWNER)[0], "claimed")
        self.assertTrue(store.mark_started(started, OWNER, 77))
        outcome, record = store.invalidate_pending(started, OWNER)
        self.assertEqual(outcome, "started")
        self.assertEqual(record["job_id"], 77)
        self.assertEqual(store.inspect(started, OWNER)["state"], "started")
        self.assertTrue(store.mark_started(started, OWNER, 77))

    def test_starting_state_survives_restart_and_new_connections(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "runs.sqlite3")
            db1 = SqliteDatabase(path)
            store1 = MiniAppRunStore(
                db1, clock=lambda: 50.0, ttl_seconds=300
            )
            token = store1.create(OWNER, {"task": "restart"})
            outcome, _ = store1.claim(token, OWNER)
            self.assertEqual(outcome, "claimed")
            db1.close()

            db2 = SqliteDatabase(path)
            self.addCleanup(db2.close)
            store2 = MiniAppRunStore(
                db2, clock=lambda: 999_999.0, ttl_seconds=300
            )
            outcome, record = store2.claim(token, OWNER)
            self.assertEqual(outcome, "in_progress")
            self.assertEqual(record["state"], "starting")
            row = db2.query_one(
                "SELECT state, job_id FROM miniapp_run_requests"
            )
            self.assertEqual(row["state"], "starting")
            self.assertIsNone(row["job_id"])
            self.assertTrue(store2.mark_started(token, OWNER, 55))
            db2.close()

            db3 = SqliteDatabase(path)
            self.addCleanup(db3.close)
            store3 = MiniAppRunStore(
                db3, clock=lambda: 999_999.0, ttl_seconds=300
            )
            outcome, record = store3.claim(token, OWNER)
            self.assertEqual(outcome, "started")
            self.assertEqual(record["job_id"], 55)
            self.assertTrue(store3.mark_started(token, OWNER, 55))
            self.assertFalse(store3.mark_started(token, OWNER, 56))

    def test_concurrent_claims_single_winner_across_connections(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "runs.sqlite3")
            setup_db = SqliteDatabase(path)
            setup_store = MiniAppRunStore(
                setup_db, clock=lambda: 100.0, ttl_seconds=300
            )
            token = setup_store.create(OWNER, {"task": "race"})
            setup_db.close()

            count = 8
            dbs = [SqliteDatabase(path) for _ in range(count)]
            stores = [
                MiniAppRunStore(db, clock=lambda: 100.0, ttl_seconds=300)
                for db in dbs
            ]
            barrier = threading.Barrier(count)
            results = []
            errors = []
            lock = threading.Lock()

            def worker(store):
                try:
                    barrier.wait(timeout=5)
                    outcome = store.claim(token, OWNER)
                    with lock:
                        results.append(outcome)
                except Exception as exc:  # pragma: no cover - failure path
                    with lock:
                        errors.append(exc)

            threads = [
                threading.Thread(target=worker, args=(store,))
                for store in stores
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
                self.assertFalse(thread.is_alive())
            for db in dbs:
                db.close()

            self.assertEqual(errors, [])
            outcomes = [outcome for outcome, _ in results]
            self.assertEqual(len(outcomes), count)
            self.assertEqual(outcomes.count("claimed"), 1)
            self.assertEqual(outcomes.count("in_progress"), count - 1)
            self.assertEqual(
                [record["state"] for _, record in results].count("starting"),
                count,
            )

    def test_concurrent_claim_and_invalidation_exclude_each_other(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "runs.sqlite3")
            setup_db = SqliteDatabase(path)
            setup_store = MiniAppRunStore(
                setup_db, clock=lambda: 100.0, ttl_seconds=300
            )
            count = 8
            tokens = [
                setup_store.create(OWNER, {"task": f"race-{index}"})
                for index in range(count)
            ]
            setup_db.close()

            for token in tokens:
                dbs = [SqliteDatabase(path) for _ in range(2)]
                stores = [
                    MiniAppRunStore(db, clock=lambda: 100.0, ttl_seconds=300)
                    for db in dbs
                ]
                barrier = threading.Barrier(2)
                results = {}
                errors = []
                lock = threading.Lock()

                def worker(name, store, action):
                    try:
                        barrier.wait(timeout=5)
                        outcome = action(store)
                        with lock:
                            results[name] = outcome
                    except Exception as exc:  # pragma: no cover - failure path
                        with lock:
                            errors.append(exc)

                claim_thread = threading.Thread(
                    target=worker, args=("claim", stores[0], lambda s: s.claim(token, OWNER))
                )
                invalidate_thread = threading.Thread(
                    target=worker,
                    args=(
                        "invalidate",
                        stores[1],
                        lambda s: s.invalidate_pending(token, OWNER),
                    ),
                )
                claim_thread.start()
                invalidate_thread.start()
                claim_thread.join(timeout=10)
                invalidate_thread.join(timeout=10)
                self.assertFalse(claim_thread.is_alive())
                self.assertFalse(invalidate_thread.is_alive())
                for db in dbs:
                    db.close()

                self.assertEqual(errors, [])
                claim_outcome = results["claim"][0]
                invalidate_outcome = results["invalidate"][0]
                if claim_outcome == "claimed":
                    self.assertEqual(invalidate_outcome, "in_progress")
                else:
                    self.assertEqual(claim_outcome, "failed")
                    self.assertEqual(invalidate_outcome, "invalidated")
                reopened = SqliteDatabase(path)
                try:
                    store = MiniAppRunStore(
                        reopened, clock=lambda: 100.0, ttl_seconds=300
                    )
                    state = store.inspect(token, OWNER)["state"]
                    self.assertEqual(
                        state,
                        "starting" if claim_outcome == "claimed" else "failed",
                    )
                finally:
                    reopened.close()

    def test_malformed_create_inputs_fail_closed(self):
        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        store = MiniAppRunStore(db, clock=FakeClock(100.0), ttl_seconds=300)

        for owner in ("", "   ", None, 5, []):
            with self.subTest(owner=owner):
                with self.assertRaises(ValueError):
                    store.create(owner, {})

        circular = {}
        circular["self"] = circular
        for payload in (
            None,
            [],
            "text",
            1,
            True,
            {"x": object()},
            {"x": float("nan")},
            {"x": float("inf")},
            {1: "a"},
            {"x": (1, 2)},
            circular,
        ):
            with self.subTest(payload=type(payload).__name__):
                with self.assertRaises(ValueError):
                    store.create(OWNER, payload)

        for reason in (5, [], {}):
            with self.subTest(reason=reason):
                with self.assertRaises(ValueError):
                    store.create(OWNER, {}, reason=reason)

        for ttl in (
            0,
            -1,
            True,
            False,
            float("nan"),
            float("inf"),
            float("-inf"),
            "300",
            None,
        ):
            with self.subTest(ttl=ttl):
                bad_ttl = MiniAppRunStore(
                    db, clock=FakeClock(100.0), ttl_seconds=ttl
                )
                with self.assertRaises(ValueError):
                    bad_ttl.create(OWNER, {})

        for clock in (
            lambda: "now",
            lambda: True,
            lambda: float("nan"),
            lambda: float("inf"),
        ):
            with self.subTest(clock=clock):
                bad_clock = MiniAppRunStore(
                    db, clock=clock, ttl_seconds=300
                )
                with self.assertRaises(ValueError):
                    bad_clock.create(OWNER, {})

        row = db.query_one("SELECT COUNT(*) AS n FROM miniapp_run_requests")
        self.assertEqual(row["n"], 0)

    def test_database_errors_propagate_without_fallback(self):
        closed = SqliteDatabase(":memory:")
        closed.close()
        with self.assertRaises(sqlite3.Error):
            MiniAppRunStore(closed)

        db = SqliteDatabase(":memory:")
        store = MiniAppRunStore(
            db, clock=FakeClock(100.0), ttl_seconds=300
        )
        token = store.create(OWNER, {"task": "x"})
        db.close()

        with self.assertRaises(sqlite3.Error):
            store.create(OWNER, {"task": "y"})
        with self.assertRaises(sqlite3.Error):
            store.inspect(token, OWNER)
        with self.assertRaises(sqlite3.Error):
            store.claim(token, OWNER)
        with self.assertRaises(sqlite3.Error):
            store.invalidate_pending(token, OWNER)
        with self.assertRaises(sqlite3.Error):
            store.mark_started(token, OWNER, 1)
        with self.assertRaises(sqlite3.Error):
            store.mark_failed(token, OWNER)


if __name__ == "__main__":
    unittest.main()
