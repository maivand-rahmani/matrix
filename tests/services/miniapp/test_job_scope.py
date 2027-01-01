"""Legacy Mini App job verbs follow the exact signed Telegram owner."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from matrix_alice.core.safety.redaction import REDACTED
from matrix_alice.integrations.storage.job_store import JobStore
from matrix_alice.services.jobs import JobService
from matrix_alice.services.miniapp import MiniApp
from matrix_alice.services.telegram.failures import FailureReporter
from tests.services.miniapp.test_miniapp import NOW, TOKEN, signed
from tests.services.telegram.test_router import RouterFixture


def truncated_note(session_id: str) -> str:
    normalized = " ".join(session_id.split())
    return normalized[:19].rstrip() + "…"


class MiniAppJobScopeTests(RouterFixture):
    USER_A = "tg:100"
    USER_B = "tg:200"
    SID_A = "ses_owner_a_private_identifier_123456789"
    SID_B = "ses_owner_b_private_identifier_987654321"

    def setUp(self):
        super().setUp()
        self.make_router(
            telegram_owner_user_ids="100,200",
            telegram_miniapp_url="https://example.org/app",
        )
        self.job_store = JobStore(self.db)
        self.jobs = JobService(
            self.settings, self.job_store, recover_on_start=False
        )
        self.router.jobs = self.jobs
        self.router.failures = FailureReporter(self.alerts, self.jobs)
        self.miniapp = MiniApp(self.router, self.settings, TOKEN)
        self.miniapp.clock = lambda: NOW

    def add_job(
        self,
        owner,
        command,
        status="failed",
        *,
        result="",
        error="",
        session_id="",
    ):
        job_id = int(
            self.jobs.start(
                owner,
                command,
                background=True,
                kind="agent",
                session_id=session_id,
            )
        )
        if status != "running":
            self.jobs.finish(job_id, status, result=result, error=error)
        return job_id

    def send(self, user, screen="weather", verb=None, args=None):
        request = {"init": signed(int(user)), "screen": screen}
        if verb is not None:
            request["verb"] = verb
            request["args"] = args or {}
        return self.miniapp.handle(json.dumps(request).encode())

    def test_work_rows_are_scoped_to_the_signed_owner(self):
        running_a = self.add_job(
            self.USER_A, "alpha running", "running", session_id=self.SID_A
        )
        failed_a = self.add_job(
            self.USER_A,
            "alpha failed",
            "failed",
            error="alpha failure " + self.SID_A,
            session_id=self.SID_A,
        )
        done_a = self.add_job(
            self.USER_A, "alpha done", "done", result="alpha result", session_id=self.SID_A
        )
        running_b = self.add_job(
            self.USER_B, "beta running", "running", session_id=self.SID_B
        )
        failed_b = self.add_job(
            self.USER_B,
            "beta failed",
            "failed",
            error="beta failure " + self.SID_B,
            session_id=self.SID_B,
        )
        done_b = self.add_job(
            self.USER_B, "beta done", "done", result="beta result", session_id=self.SID_B
        )

        status, body = self.send(100, screen="plan")
        self.assertEqual(status, 200)
        work = body["data"]["work"]
        self.assertEqual([row["id"] for row in work["running"]], [running_a])
        self.assertEqual([row["id"] for row in work["failed"]], [failed_a])
        self.assertEqual([row["id"] for row in work["done"]], [done_a])
        raw = json.dumps(body, ensure_ascii=False)
        for secret in ("beta running", "beta failed", "beta done", self.SID_A, self.SID_B):
            self.assertNotIn(secret, raw)

        status, body = self.send(100, screen="today")
        self.assertEqual(status, 200)
        attention = {
            item["kind"]: item.get("count") for item in body["data"]["attention"]
        }
        self.assertEqual(attention.get("jobs"), 1)

        status, body = self.send(200, screen="plan")
        self.assertEqual(status, 200)
        work = body["data"]["work"]
        self.assertEqual([row["id"] for row in work["running"]], [running_b])
        self.assertEqual([row["id"] for row in work["failed"]], [failed_b])
        self.assertEqual([row["id"] for row in work["done"]], [done_b])
        raw = json.dumps(body, ensure_ascii=False)
        for secret in ("alpha running", "alpha failed", "alpha done", self.SID_A, self.SID_B):
            self.assertNotIn(secret, raw)

    def test_uncertain_job_statuses_are_unresolved_not_done_or_running(self):
        retry_a = int(
            self.jobs.start(
                self.USER_A,
                "alpha retry " + self.SID_A,
                background=True,
                kind="agent",
                session_id=self.SID_A,
            )
        )
        retry_b = int(
            self.jobs.start(
                self.USER_B,
                "beta retry " + self.SID_B,
                background=True,
                kind="agent",
                session_id=self.SID_B,
            )
        )
        recovered = self.jobs.recover_stale(
            reason="stale/orphaned running job recovered"
        )
        self.assertEqual({job["id"] for job in recovered}, {retry_a, retry_b})
        self.assertEqual(self.job_store.get(retry_a)["status"], "retry")
        self.assertEqual(self.job_store.get(retry_b)["status"], "retry")
        running_a = self.add_job(self.USER_A, "alpha running", "running")
        cancel_a = self.add_job(
            self.USER_A,
            "alpha cancel requested",
            "cancel_requested",
            session_id=self.SID_A,
        )
        unknown_a = self.add_job(
            self.USER_A,
            "alpha unknown " + self.SID_A,
            "unknown",
            session_id=self.SID_A,
        )
        done_a = self.add_job(
            self.USER_A, "alpha done", "done", result="alpha result"
        )
        running_b = self.add_job(self.USER_B, "beta running", "running")
        cancel_b = self.add_job(
            self.USER_B,
            "beta cancel requested",
            "cancel_requested",
            session_id=self.SID_B,
        )
        unknown_b = self.add_job(
            self.USER_B,
            "beta unknown " + self.SID_B,
            "unknown",
            session_id=self.SID_B,
        )
        done_b = self.add_job(
            self.USER_B, "beta done", "done", result="beta result"
        )

        status, body = self.send(100, screen="plan")
        self.assertEqual(status, 200)
        work = body["data"]["work"]
        self.assertEqual([row["id"] for row in work["running"]], [running_a])
        self.assertEqual([row["id"] for row in work["done"]], [done_a])
        unresolved = {row["id"]: row for row in work["unresolved"]}
        self.assertEqual(set(unresolved), {cancel_a, unknown_a, retry_a})
        self.assertEqual(
            unresolved[cancel_a],
            {
                "id": cancel_a,
                "title": "alpha cancel requested",
                "status": "cancel_requested",
            },
        )
        self.assertEqual(
            unresolved[unknown_a],
            {
                "id": unknown_a,
                "title": "alpha unknown [REDACTED]",
                "status": "unknown",
            },
        )
        self.assertEqual(
            unresolved[retry_a],
            {
                "id": retry_a,
                "title": "alpha retry [REDACTED]",
                "status": "unknown",
            },
        )
        done_ids = {row["id"] for row in work["done"]}
        running_ids = {row["id"] for row in work["running"]}
        self.assertNotIn(cancel_a, done_ids)
        self.assertNotIn(unknown_a, done_ids)
        self.assertNotIn(retry_a, done_ids)
        self.assertNotIn(cancel_a, running_ids)
        self.assertNotIn(unknown_a, running_ids)
        self.assertNotIn(retry_a, running_ids)
        raw = json.dumps(body, ensure_ascii=False)
        for secret in (
            "beta running",
            "beta cancel requested",
            "beta unknown",
            "beta retry",
            "beta done",
            self.SID_A,
            self.SID_B,
        ):
            self.assertNotIn(secret, raw)
        self.assertIn("[REDACTED]", raw)
        self.assertEqual(self.job_store.get(retry_a)["status"], "retry")

        status, body = self.send(200, screen="plan")
        self.assertEqual(status, 200)
        work = body["data"]["work"]
        self.assertEqual([row["id"] for row in work["running"]], [running_b])
        self.assertEqual([row["id"] for row in work["done"]], [done_b])
        unresolved = {row["id"]: row for row in work["unresolved"]}
        self.assertEqual(set(unresolved), {cancel_b, unknown_b, retry_b})
        self.assertEqual(unresolved[cancel_b]["status"], "cancel_requested")
        self.assertEqual(unresolved[unknown_b]["status"], "unknown")
        self.assertEqual(
            unresolved[retry_b],
            {
                "id": retry_b,
                "title": "beta retry [REDACTED]",
                "status": "unknown",
            },
        )
        done_ids = {row["id"] for row in work["done"]}
        running_ids = {row["id"] for row in work["running"]}
        self.assertNotIn(cancel_b, done_ids)
        self.assertNotIn(unknown_b, done_ids)
        self.assertNotIn(retry_b, done_ids)
        self.assertNotIn(cancel_b, running_ids)
        self.assertNotIn(unknown_b, running_ids)
        self.assertNotIn(retry_b, running_ids)
        raw = json.dumps(body, ensure_ascii=False)
        for secret in (
            "alpha running",
            "alpha cancel requested",
            "alpha unknown",
            "alpha retry",
            "alpha done",
            self.SID_A,
            self.SID_B,
        ):
            self.assertNotIn(secret, raw)
        self.assertIn("[REDACTED]", raw)
        self.assertEqual(self.job_store.get(retry_b)["status"], "retry")

    def test_other_owner_cannot_show_retry_or_drop_jobs(self):
        done_a = self.add_job(
            self.USER_A,
            "alpha done",
            "done",
            result="first line\nAuthorization: Bearer abcdefghijklmnop\n"
            + self.SID_A,
            session_id=self.SID_A,
        )
        done_b = self.add_job(
            self.USER_B, "beta done", "done", result="beta result", session_id=self.SID_B
        )
        retry_a = self.add_job(self.USER_A, "alpha retry", "failed")
        retry_b = self.add_job(self.USER_B, "beta retry", "failed")
        drop_a = self.add_job(self.USER_A, "alpha drop", "failed")
        drop_b = self.add_job(self.USER_B, "beta drop", "failed")

        status, body = self.send(100, verb="job.show", args={"id": done_b})
        self.assertEqual(status, 200)
        self.assertEqual((body["ok"], body["say"]), (False, "gone"))
        raw = json.dumps(body, ensure_ascii=False)
        self.assertNotIn("beta done", raw)
        self.assertNotIn(self.SID_B, raw)
        self.assertNotIn(truncated_note(self.SID_B), raw)

        status, body = self.send(100, verb="job.show", args={"id": done_a})
        self.assertEqual((status, body["ok"]), (200, True))
        result = body["result"]
        self.assertIn("alpha done", result)
        self.assertIn("first line", result)
        self.assertIn("Authorization: Bearer [REDACTED]", result)
        self.assertNotIn("abcdefghijklmnop", result)
        self.assertIn(REDACTED, result)
        self.assertIn("[сессия [REDACTED]]", result)
        self.assertNotIn(self.SID_A, result)
        self.assertNotIn(truncated_note(self.SID_A), result)
        self.assertNotIn(self.SID_A[:19], result)
        self.assertNotIn("ses_", result)

        status, body = self.send(200, verb="job.show", args={"id": done_b})
        self.assertEqual((status, body["ok"]), (200, True))
        self.assertIn("beta done", body["result"])
        self.assertNotIn(self.SID_B, body["result"])

        status, body = self.send(200, verb="job.show", args={"id": done_a})
        self.assertEqual((status, body["ok"], body["say"]), (200, False, "gone"))

        for owner, foreign_retry, foreign_drop in (
            (100, retry_b, drop_b),
            (200, retry_a, drop_a),
        ):
            status, body = self.send(owner, verb="job.retry", args={"id": foreign_retry})
            self.assertEqual((status, body["ok"], body["say"]), (200, False, "gone"))
            self.assertEqual(self.jobs.get(foreign_retry)["status"], "failed")
            self.assertEqual(self.conversation.requests, [])

            status, body = self.send(owner, verb="job.drop", args={"id": foreign_drop})
            self.assertEqual((status, body["ok"], body["say"]), (200, False, "gone"))
            self.assertEqual(self.jobs.get(foreign_drop)["status"], "failed")

        status, body = self.send(100, verb="job.retry", args={"id": retry_a})
        self.assertEqual((status, body["ok"], body["say"]), (200, True, "sent"))
        self.assertEqual(self.jobs.get(retry_a)["status"], "dismissed")
        self.assertEqual(self.conversation.requests[-1].utterance, "alpha retry")

        status, body = self.send(200, verb="job.retry", args={"id": retry_b})
        self.assertEqual((status, body["ok"], body["say"]), (200, True, "sent"))
        self.assertEqual(self.jobs.get(retry_b)["status"], "dismissed")
        self.assertEqual(self.conversation.requests[-1].utterance, "beta retry")

        status, body = self.send(100, verb="job.drop", args={"id": drop_a})
        self.assertEqual((status, body["ok"], body["say"]), (200, True, "saved"))
        self.assertEqual(self.jobs.get(drop_a)["status"], "dismissed")

        status, body = self.send(200, verb="job.drop", args={"id": drop_b})
        self.assertEqual((status, body["ok"], body["say"]), (200, True, "saved"))
        self.assertEqual(self.jobs.get(drop_b)["status"], "dismissed")

    def test_unverifiable_ownership_fails_closed_before_delegating(self):
        class FakeJobs:
            def __init__(self, *, result=None, error=None):
                self.result = result
                self.error = error
                self.format_calls = []

            def get(self, job_id, user_id=None):
                if self.error is not None:
                    raise self.error
                return self.result

            def format_result(self, *args, **kwargs):
                self.format_calls.append((args, kwargs))
                return "must not be formatted"

        cases = (
            FakeJobs(error=RuntimeError("private-job-marker")),
            FakeJobs(result=None),
            FakeJobs(
                result={
                    "id": 1,
                    "user_id": self.USER_B,
                    "command": "beta private",
                    "session_id": self.SID_B,
                    "status": "failed",
                }
            ),
            FakeJobs(result={"id": 1, "command": "no owner", "status": "failed"}),
            SimpleNamespace(format_result=lambda *args, **kwargs: "must not be formatted"),
        )
        calls = []
        self.router._job_button = lambda ctx, parts: calls.append(parts) or SimpleNamespace(
            show_alert=False
        )
        with patch("matrix_alice.services.miniapp.service.log") as logged:
            for fake in cases:
                self.router.jobs = fake
                for verb in ("job.show", "job.retry", "job.drop"):
                    status, body = self.send(100, verb=verb, args={"id": 1})
                    self.assertEqual(status, 200)
                    self.assertEqual((body["ok"], body["say"]), (False, "gone"))
                    self.assertNotIn("private-job-marker", json.dumps(body))
                if isinstance(fake, FakeJobs):
                    self.assertEqual(fake.format_calls, [])
        self.assertEqual(calls, [])
        self.assertFalse(
            any(
                "private-job-marker" in repr(call)
                for call in logged.call_args_list
            )
        )

    def test_work_rows_filter_unverifiable_job_ownership(self):
        class LooseJobs:
            def active(self, user_id):
                return [
                    {
                        "id": 1,
                        "user_id": "tg:100",
                        "command": "alpha running",
                        "status": "running",
                    },
                    {
                        "id": 2,
                        "user_id": "tg:200",
                        "command": "beta running",
                        "status": "running",
                    },
                ]

            def recent(self, user_id, limit=5):
                return [
                    {
                        "id": 3,
                        "user_id": "tg:100",
                        "command": "alpha done",
                        "status": "done",
                    },
                    {
                        "id": 4,
                        "user_id": "tg:200",
                        "command": "beta done",
                        "status": "done",
                    },
                ][:limit]

            def failed(self, user_id=None, limit=20):
                return [
                    {
                        "id": 5,
                        "user_id": "tg:100",
                        "command": "alpha failed",
                        "status": "failed",
                    },
                    {
                        "id": 6,
                        "user_id": "tg:200",
                        "command": "beta failed",
                        "status": "failed",
                    },
                ][:limit]

        self.router.jobs = LooseJobs()
        status, body = self.send(100, screen="plan")
        self.assertEqual(status, 200)
        work = body["data"]["work"]
        self.assertEqual([row["id"] for row in work["running"]], [1])
        self.assertEqual([row["id"] for row in work["failed"]], [5])
        self.assertEqual([row["id"] for row in work["done"]], [3])
        raw = json.dumps(body, ensure_ascii=False)
        for secret in ("beta running", "beta done", "beta failed"):
            self.assertNotIn(secret, raw)

        status, body = self.send(100, screen="today")
        self.assertEqual(status, 200)
        attention = {
            item["kind"]: item.get("count") for item in body["data"]["attention"]
        }
        self.assertEqual(attention.get("jobs"), 1)


if __name__ == "__main__":
    unittest.main()
