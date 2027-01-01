import threading
import time
import unittest
from unittest.mock import patch

from matrix_alice.config import Settings
from matrix_alice.services.dialogue.state import (
    ProcessedRequestTracker,
    UserRegistry,
    UserState,
)


class FakeModel:
    def __init__(self, key):
        self.key = key


class FakeOpenCode:
    def __init__(self):
        self.created = []
        self.models_set = []
        self.deleted = []
        self.interrupted = []
        self.deleted_event = threading.Event()

    def create_session(self, title, directory, model=None):
        self.created.append((title, directory, model))
        return f"sid-{len(self.created)}"

    def set_model(self, sid, model):
        self.models_set.append((sid, model))
        return True

    def delete_session(self, sid):
        self.deleted.append(sid)
        self.deleted_event.set()

    def interrupt(self, sid):
        self.interrupted.append(sid)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(session_ttl=60, dialog_mode_default=True)
        self.opencode = FakeOpenCode()
        self.registry = UserRegistry(self.opencode, self.settings)

    def test_registry_returns_same_state(self):
        self.assertIs(self.registry.get("u1"), self.registry.get("u1"))
        self.assertIsNot(self.registry.get("u1"), self.registry.get("u2"))

    def test_session_creation_expiry_and_force_new(self):
        st = self.registry.get("u1")
        sid, fresh = st.session()
        self.assertEqual((sid, fresh), ("sid-1", True))
        self.assertEqual(
            self.opencode.created[0], ("alice:u1", "/srv/alice-workspace", None)
        )
        sid2, fresh2 = st.session()
        self.assertEqual((sid2, fresh2), ("sid-1", False))

        old_used = st.last_used
        st.last_used = old_used - 61
        sid3, fresh3 = st.session()
        self.assertEqual(sid3, "sid-2")
        self.assertTrue(fresh3)
        self.assertEqual(st.oc_session, "sid-2")

        sid4, fresh4 = st.session(force_new=True)
        self.assertEqual((sid4, fresh4), ("sid-3", True))
        self.assertEqual(st.oc_session, "sid-3")

    def test_interrupt(self):
        st = self.registry.get("u1")
        st.session()
        st.interrupt()
        self.assertEqual(self.opencode.interrupted, ["sid-1"])

    def test_model_is_created_and_switched(self):
        st = self.registry.get("u1")
        quick = FakeModel("quick")
        deep = FakeModel("deep")
        sid, fresh = st.session(model=quick)
        self.assertEqual((sid, fresh), ("sid-1", True))
        self.assertEqual(self.opencode.created[-1][2], quick)
        self.assertEqual(st.oc_model_key, "quick")
        sid2, fresh2 = st.session(model=quick)
        self.assertEqual((sid2, fresh2), ("sid-1", False))
        self.assertEqual(self.opencode.models_set, [])
        st.session(model=deep)
        self.assertEqual(self.opencode.models_set, [("sid-1", deep)])
        self.assertEqual(st.oc_model_key, "deep")

    def test_drop_session_clears_and_deletes_async(self):
        st = self.registry.get("u1")
        st.session()
        st.record_direct_exchange("вопрос", "ответ")
        st.answer_ready = True
        st.last_progress = "работаю"
        st.pending = object()
        st.drop_session()
        self.assertIsNone(st.oc_session)
        self.assertFalse(st.answer_ready)
        self.assertEqual(st.last_progress, "")
        self.assertIsNone(st.pending)
        self.assertEqual(st.direct_history, [])
        self.assertTrue(self.opencode.deleted_event.wait(1))
        self.assertEqual(self.opencode.deleted, ["sid-1"])

    def test_direct_history_trimmed_to_setting(self):
        settings = Settings(direct_history_messages=3)
        st = UserState("u1", self.opencode, settings)
        st.record_direct_exchange("q1", "a1")
        st.record_direct_exchange("q2", "a2")
        self.assertEqual(len(st.direct_history), 3)
        self.assertEqual(
            st.direct_history,
            [
                {"role": "user", "content": "q1"},
                {"role": "assistant", "content": "a1"},
                {"role": "user", "content": "q2"},
                {"role": "assistant", "content": "a2"},
            ][-3:],
        )
        st.clear_direct_history()
        self.assertEqual(st.direct_history, [])

    def test_cleanup_only_idle_expired_sessions(self):
        st = self.registry.get("u1")
        st.session()
        st.last_used = time.time() - 61
        st.busy = True
        self.registry.cleanup_once()
        self.assertEqual(st.oc_session, "sid-1")

        st.busy = False
        self.registry.cleanup_once()
        self.assertIsNone(st.oc_session)

    def test_processed_request_tracker(self):
        tracker = ProcessedRequestTracker()
        self.assertFalse(tracker.already_processed("s:1"))
        self.assertTrue(tracker.already_processed("s:1"))
        self.assertFalse(tracker.already_processed("s:2"))
        with patch("matrix_alice.services.dialogue.state.time.time", return_value=1000.0):
            tracker._seen["s:1"] = 0.0
            self.assertFalse(tracker.already_processed("s:1"))


if __name__ == "__main__":
    unittest.main()
