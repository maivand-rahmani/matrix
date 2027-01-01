import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace

from matrix_alice.config import Settings
from matrix_alice.services.agent.session_context import (
    SessionContextManager,
    usage_tokens,
)


class FakeClient:
    def __init__(
        self,
        usage=None,
        compact_result=True,
        compact_error=None,
        inbox=None,
        inbox_error=None,
        usage_error=None,
    ):
        self.usage = usage
        self.usage_error = usage_error
        self.compact_result = compact_result
        self.compact_error = compact_error
        self.inbox = inbox
        self.inbox_error = inbox_error
        self.usage_calls = []
        self.compact_calls = []
        self.inbox_calls = []

    def context_usage(self, session_id):
        self.usage_calls.append(session_id)
        if self.usage_error is not None:
            raise self.usage_error
        if isinstance(self.usage, list):
            if not self.usage:
                return {}
            item = self.usage.pop(0)
        else:
            item = self.usage
        if isinstance(item, Exception):
            raise item
        return item

    def compact_session(self, session_id, delivery="steer"):
        self.compact_calls.append((session_id, delivery))
        if self.compact_error is not None:
            raise self.compact_error
        return self.compact_result

    def session_inbox(self, session_id):
        self.inbox_calls.append(session_id)
        if self.inbox_error is not None:
            raise self.inbox_error
        return self.inbox if self.inbox is not None else []


class NoContextClient:
    pass


class NoCompactClient:
    def __init__(self, usage):
        self.usage = usage
        self.usage_calls = []

    def context_usage(self, session_id):
        self.usage_calls.append(session_id)
        return self.usage


def make_settings(**kwargs):
    defaults = {
        "agent_context_compact_tokens": 100,
        "agent_context_max_compactions": 2,
        "agent_context_compact_retries": 1,
        "agent_context_compact_retry_delay_seconds": 0.0,
        "agent_context_compact_delivery": "steer",
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


class FakeCreate:
    def __init__(self, new_sid="sid-new"):
        self.new_sid = new_sid
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.new_sid


def usage(total, measured=None):
    data = {"estimatedTotal": total}
    if measured is not None:
        data["window"] = {"measured": measured}
    return data


class UsageTokensTests(unittest.TestCase):
    def test_extracts_max_of_estimated_and_measured(self):
        self.assertEqual(usage_tokens(usage(500, 300)), 500)
        self.assertEqual(usage_tokens(usage(100, 900)), 900)
        self.assertEqual(
            usage_tokens({"estimated_total": "250", "tokens": 200}), 250
        )
        self.assertEqual(
            usage_tokens({"data": {"estimatedTotal": 42, "window": {}}}),
            42,
        )
        self.assertEqual(usage_tokens(None), 0)
        self.assertEqual(usage_tokens({"window": {"measured": "bad"}}), 0)


class SessionContextManagerTests(unittest.TestCase):
    def test_defaults_from_settings(self):
        manager = SessionContextManager(FakeClient(), Settings())
        self.assertEqual(manager.threshold, 150000)
        self.assertEqual(manager.max_compactions, 2)
        self.assertEqual(manager.compact_retries, 2)
        self.assertEqual(manager.retry_delay_seconds, 0.2)
        self.assertEqual(manager.delivery, "steer")

    def test_under_threshold_reuses_session_without_actions(self):
        client = FakeClient(usage=usage(50, 40), inbox=[])
        create = FakeCreate()
        manager = SessionContextManager(
            client, make_settings(agent_context_compact_tokens=100)
        )
        result = manager.maybe_compact("sid-1", create, user_id="u1")
        self.assertEqual(result, "sid-1")
        self.assertEqual(client.usage_calls, ["sid-1"])
        self.assertEqual(client.compact_calls, [])
        self.assertEqual(client.inbox_calls, [])
        self.assertEqual(create.calls, 0)

    def test_over_threshold_compacts_and_keeps_session_when_usage_drops(self):
        client = FakeClient(
            usage=[usage(500), usage(120, 100)],
            compact_result={"ok": True},
            inbox=[],
        )
        create = FakeCreate()
        manager = SessionContextManager(
            client, make_settings(agent_context_compact_tokens=150)
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = manager.maybe_compact("sid-1", create, user_id="u1")
        self.assertEqual(result, "sid-1")
        self.assertEqual(create.calls, 0)
        self.assertEqual(client.compact_calls, [("sid-1", "steer")])
        self.assertEqual(client.usage_calls, ["sid-1", "sid-1"])
        logs = buf.getvalue()
        self.assertIn("context usage over threshold", logs)
        self.assertIn("compaction requested", logs)
        self.assertIn("context compacted", logs)
        self.assertIn("sid-1", logs)
        self.assertIn("500", logs)
        self.assertIn("120", logs)

    def test_compaction_error_rotates_to_new_session(self):
        client = FakeClient(
            usage=usage(500),
            compact_error=RuntimeError("compact boom"),
            inbox=[],
        )
        create = FakeCreate("sid-2")
        manager = SessionContextManager(client, make_settings())
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = manager.maybe_compact("sid-1", create, user_id="u1")
        self.assertEqual(result, "sid-2")
        self.assertEqual(create.calls, 1)
        self.assertEqual(client.compact_calls, [("sid-1", "steer")])
        self.assertEqual(len(client.usage_calls), 1)
        logs = buf.getvalue()
        self.assertIn("compaction request failed", logs)
        self.assertIn("session rotated", logs)
        self.assertIn("old_session sid-1", logs)
        self.assertIn("new_session sid-2", logs)

    def test_compact_unsupported_none_rotates(self):
        client = FakeClient(usage=usage(500), compact_result=None, inbox=[])
        create = FakeCreate("sid-2")
        manager = SessionContextManager(client, make_settings())
        result = manager.maybe_compact("sid-1", create)
        self.assertEqual(result, "sid-2")
        self.assertEqual(create.calls, 1)
        self.assertEqual(len(client.usage_calls), 1)

    def test_still_over_after_compact_retries_then_rotates(self):
        sleeps = []
        client = FakeClient(
            usage=[usage(300), usage(250), usage(200)],
            compact_result={"ok": True},
            inbox=[],
        )
        create = FakeCreate("sid-2")
        settings = make_settings(
            agent_context_compact_retries=2,
            agent_context_compact_retry_delay_seconds=0.5,
        )
        manager = SessionContextManager(client, settings, sleep=sleeps.append)
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = manager.maybe_compact("sid-1", create, user_id="u1")
        self.assertEqual(result, "sid-2")
        self.assertEqual(create.calls, 1)
        self.assertEqual(sleeps, [0.5])
        self.assertEqual(len(client.usage_calls), 3)
        self.assertEqual(client.compact_calls, [("sid-1", "steer")])
        logs = buf.getvalue()
        self.assertIn("still over threshold", logs)
        self.assertIn("session rotated", logs)

    def test_verification_can_compact_on_second_check(self):
        sleeps = []
        client = FakeClient(
            usage=[usage(300), usage(250), usage(50)],
            compact_result={"ok": True},
            inbox=[],
        )
        create = FakeCreate()
        settings = make_settings(
            agent_context_compact_retries=2,
            agent_context_compact_retry_delay_seconds=0.25,
        )
        manager = SessionContextManager(client, settings, sleep=sleeps.append)
        result = manager.maybe_compact("sid-1", create)
        self.assertEqual(result, "sid-1")
        self.assertEqual(create.calls, 0)
        self.assertEqual(sleeps, [0.25])
        self.assertEqual(len(client.usage_calls), 3)

    def test_pending_compaction_skips_duplicate_request(self):
        client = FakeClient(
            usage=[usage(500), usage(50)],
            inbox=[{"type": "compaction", "status": "queued"}],
        )
        create = FakeCreate()
        manager = SessionContextManager(client, make_settings())
        result = manager.maybe_compact("sid-1", create)
        self.assertEqual(result, "sid-1")
        self.assertEqual(client.compact_calls, [])
        self.assertEqual(create.calls, 0)
        self.assertEqual(len(client.usage_calls), 2)

    def test_pending_compaction_still_over_rotates(self):
        client = FakeClient(
            usage=[usage(500), usage(500)],
            inbox=[{"type": "compaction"}],
        )
        create = FakeCreate("sid-2")
        manager = SessionContextManager(client, make_settings())
        result = manager.maybe_compact("sid-1", create)
        self.assertEqual(result, "sid-2")
        self.assertEqual(client.compact_calls, [])
        self.assertEqual(create.calls, 1)

    def test_max_compactions_reached_rotates_without_compact(self):
        client = FakeClient(
            usage=[usage(500), usage(50), usage(500)], inbox=[]
        )
        create = FakeCreate("sid-2")
        settings = make_settings(agent_context_max_compactions=1)
        manager = SessionContextManager(client, settings)
        self.assertEqual(
            manager.maybe_compact("sid-1", create), "sid-1"
        )
        self.assertEqual(len(client.compact_calls), 1)
        result = manager.maybe_compact("sid-1", create)
        self.assertEqual(result, "sid-2")
        self.assertEqual(len(client.compact_calls), 1)
        self.assertEqual(create.calls, 1)

    def test_gracefully_degrades_without_context_methods(self):
        client = NoContextClient()
        create = FakeCreate("sid-new")
        manager = SessionContextManager(client, make_settings())
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(
                manager.maybe_compact("sid-old", create, user_id="u1"),
                "sid-old",
            )
            self.assertEqual(
                manager.ensure_session("u1", "sid-old", create), "sid-old"
            )
        self.assertIn("context management unavailable", buf.getvalue())
        self.assertEqual(create.calls, 0)
        self.assertEqual(
            manager.ensure_session("u1", None, create), "sid-new"
        )
        self.assertEqual(create.calls, 1)

    def test_usage_error_degrades_and_keeps_existing_session(self):
        client = FakeClient(
            usage_error=RuntimeError("usage down"), inbox=[]
        )
        create = FakeCreate("sid-2")
        manager = SessionContextManager(client, make_settings())
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = manager.maybe_compact("sid-1", create, user_id="u1")
        self.assertEqual(result, "sid-1")
        self.assertEqual(create.calls, 0)
        self.assertEqual(client.compact_calls, [])
        logs = buf.getvalue()
        self.assertIn("context usage failed", logs)
        self.assertIn("context management skipped", logs)

    def test_inbox_error_is_non_fatal(self):
        client = FakeClient(
            usage=[usage(500), usage(50)],
            compact_result={"ok": True},
            inbox_error=RuntimeError("inbox down"),
        )
        create = FakeCreate()
        manager = SessionContextManager(client, make_settings())
        with redirect_stdout(io.StringIO()):
            result = manager.maybe_compact("sid-1", create)
        self.assertEqual(result, "sid-1")
        self.assertEqual(client.compact_calls, [("sid-1", "steer")])
        self.assertEqual(create.calls, 0)

    def test_verification_usage_error_rotates(self):
        client = FakeClient(
            usage=[usage(500), RuntimeError("usage down")],
            compact_result={"ok": True},
            inbox=[],
        )
        create = FakeCreate("sid-2")
        manager = SessionContextManager(client, make_settings())
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = manager.maybe_compact("sid-1", create)
        self.assertEqual(result, "sid-2")
        self.assertEqual(create.calls, 1)
        self.assertIn("compaction verification unavailable", buf.getvalue())

    def test_missing_compact_method_rotates_when_over_threshold(self):
        client = NoCompactClient(usage=usage(500))
        create = FakeCreate("sid-2")
        manager = SessionContextManager(client, make_settings())
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = manager.maybe_compact("sid-1", create)
        self.assertEqual(result, "sid-2")
        self.assertEqual(create.calls, 1)
        self.assertEqual(client.usage_calls, ["sid-1"])
        logs = buf.getvalue()
        self.assertIn("compaction unsupported", logs)
        self.assertIn("session rotated", logs)

    def test_over_threshold_without_create_callback_keeps_session(self):
        client = FakeClient(usage=usage(500), compact_error=RuntimeError("no"))
        manager = SessionContextManager(client, make_settings())
        buf = io.StringIO()
        with redirect_stdout(buf):
            result = manager.maybe_compact("sid-1")
        self.assertEqual(result, "sid-1")
        self.assertIn("rotation unavailable", buf.getvalue())

    def test_delivery_setting_and_queue_override(self):
        client = FakeClient(
            usage=[usage(500), usage(50)],
            compact_result={"ok": True},
            inbox=[],
        )
        settings = make_settings(agent_context_compact_delivery="queue")
        manager = SessionContextManager(client, settings)
        self.assertEqual(manager.delivery, "queue")
        manager.maybe_compact("sid-1", FakeCreate())
        self.assertEqual(client.compact_calls, [("sid-1", "queue")])

        client2 = FakeClient(
            usage=[usage(500), usage(50)],
            compact_result={"ok": True},
            inbox=[],
        )
        manager2 = SessionContextManager(client2, make_settings())
        manager2.maybe_compact("sid-1", FakeCreate(), delivery="queue")
        self.assertEqual(client2.compact_calls, [("sid-1", "queue")])

    def test_ensure_session_creates_and_passes_create_arguments(self):
        client = FakeClient(usage=[], inbox=[])
        manager = SessionContextManager(client, make_settings())
        calls = []

        def create(prefix, suffix=""):
            calls.append((prefix, suffix))
            return f"{prefix}-{suffix}"

        result = manager.ensure_session(
            "u1",
            None,
            create,
            create_args=("a",),
            create_kwargs={"suffix": "b"},
        )
        self.assertEqual(result, "a-b")
        self.assertEqual(calls, [("a", "b")])
        self.assertEqual(client.usage_calls, [])

    def test_ensure_session_reuses_existing_after_compact_check(self):
        client = FakeClient(usage=usage(50), inbox=[])
        create = FakeCreate()
        manager = SessionContextManager(client, make_settings())
        self.assertEqual(
            manager.ensure_session("u1", "sid-1", create), "sid-1"
        )
        self.assertEqual(client.usage_calls, ["sid-1"])
        self.assertEqual(create.calls, 0)

    def test_invalid_delivery_setting_falls_back_to_steer(self):
        client = FakeClient(
            usage=[usage(500), usage(50)],
            compact_result={"ok": True},
            inbox=[],
        )
        settings = make_settings(agent_context_compact_delivery="weird")
        manager = SessionContextManager(client, settings)
        self.assertEqual(manager.delivery, "steer")
        manager.maybe_compact("sid-1", FakeCreate())
        self.assertEqual(client.compact_calls, [("sid-1", "steer")])


if __name__ == "__main__":
    unittest.main()
