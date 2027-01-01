"""Per-user conversation state, OpenCode sessions and duplicate protection."""

from __future__ import annotations

import threading
import time

from ...core.dialogue.models import PendingConfirmation
from ...observability import log


def _delete_session_async(opencode, sid):
    if not sid:
        return
    try:
        opencode.delete_session(sid)
        log("session deleted", sid)
    except Exception as exc:
        log("session delete failed", sid, exc)


class UserState:
    """Per-user agent state: one OpenCode session, one running task at a time."""

    def __init__(self, user_id, opencode, settings, session_context=None):
        self.user_id = user_id
        self._opencode = opencode
        self._settings = settings
        self._session_context = session_context
        self.lock = threading.Lock()
        self.oc_session = None
        self.last_used = 0.0
        self.busy = False
        self.cancel = False
        self.last_answer = ""
        self.answer_ready = False
        self.last_progress = ""
        self.current_command = ""
        self.dialog_mode = settings.dialog_mode_default
        self.pending: PendingConfirmation | None = None
        self.closed = False
        self.direct_history: list[dict[str, str]] = []
        self.oc_model_key = ""
        self.current_job_id = ""
        self.transport = "yandex"
        self.last_full_answer = ""
        self.background_task = False
        self.silent_progress = False
        self.force_telegram = False
        self.chat_id = ""
        self.surface = "yandex_voice"
        self.canonical_user_id = ""
        self.on_phone = False  # the latest request came from a phone
        self.agent_override = ""
        self.agent_model_override = None
        self.direct_model_override = None
        self.response_style_override = ""
        self.last_command = ""
        self.last_repeat_at = 0.0
        self.oc_agent_key = ""
        self.last_compaction = {}

    def clear_direct_history(self):
        self.direct_history = []

    def record_direct_exchange(self, user_text, assistant_text):
        self.direct_history.extend(
            [
                {"role": "user", "content": user_text},
                {"role": "assistant", "content": assistant_text},
            ]
        )
        limit = max(0, int(self._settings.direct_history_messages))
        if limit == 0:
            self.direct_history = []
        elif len(self.direct_history) > limit:
            self.direct_history = self.direct_history[-limit:]

    def drop_session(self, delete=True):
        sid = self.oc_session
        self.oc_session = None
        self.oc_model_key = ""
        self.oc_agent_key = ""
        self.oc_agent_key = ""
        self.last_used = 0.0
        self.answer_ready = False
        self.last_progress = ""
        self.pending = None
        self.clear_direct_history()
        if delete and sid:
            threading.Thread(
                target=_delete_session_async,
                args=(self._opencode, sid),
                daemon=True,
            ).start()

    def _create_session(self, model=None, agent=None):
        title = f"alice:{self.user_id[:8]}"
        kwargs = {}
        if model is not None:
            kwargs["model"] = model
        agent_id = str(agent or "").strip()
        if agent_id:
            try:
                return self._opencode.create_session(
                    title,
                    self._settings.opencode_dir,
                    agent=agent_id,
                    **kwargs,
                )
            except TypeError:
                pass
        return self._opencode.create_session(
            title,
            self._settings.opencode_dir,
            **kwargs,
        )

    def session(self, force_new=False, model=None, agent=None):
        now = time.time()
        model_key = getattr(model, "key", "") if model is not None else ""
        agent_key = str(agent or "").strip()
        if force_new and self.oc_session:
            self.drop_session()
        if self.oc_session and (now - self.last_used) < self._settings.session_ttl:
            if model is not None and model_key and model_key != self.oc_model_key:
                try:
                    if self._opencode.set_model(self.oc_session, model):
                        self.oc_model_key = model_key
                except Exception as exc:
                    log("agent model switch failed", model_key, repr(exc))
            if (
                agent_key
                and agent_key != self.oc_agent_key
                and callable(getattr(self._opencode, "set_agent", None))
            ):
                try:
                    if self._opencode.set_agent(self.oc_session, agent_key):
                        self.oc_agent_key = agent_key
                except Exception as exc:
                    log("agent switch failed", agent_key, repr(exc))
            sid = self.oc_session
            rotated = False
            if self._session_context is not None:
                old_sid = sid
                try:
                    candidate = self._session_context.maybe_compact(
                        old_sid,
                        lambda: self._create_session(model, agent_key),
                        user_id=self.user_id,
                    )
                    sid = candidate or old_sid
                except Exception as exc:
                    log(
                        "session context management failed",
                        old_sid,
                        repr(exc),
                    )
                    sid = old_sid
                if sid != old_sid:
                    self.oc_session = sid
                    self.oc_model_key = model_key if model is not None else ""
                    self.oc_agent_key = agent_key
                    self.last_used = now
                    _delete_session_async(self._opencode, old_sid)
                    log("session rotated", old_sid, sid, "user", self.user_id[:8])
                    return sid, True
            self.last_used = now
            return sid, False
        self.drop_session()
        sid = self._create_session(model, agent_key)
        if model is not None:
            self.oc_model_key = model_key
        if agent_key:
            self.oc_agent_key = agent_key
        self.oc_session = sid
        self.last_used = now
        log(
            "session created",
            sid,
            "user",
            self.user_id[:8],
            "model",
            self.oc_model_key or "default",
            "agent",
            self.oc_agent_key or "default",
        )
        return sid, True

    def interrupt(self):
        sid = self.oc_session
        if not sid:
            return
        try:
            self._opencode.interrupt(sid)
            log("interrupted", sid)
        except Exception as exc:
            log("interrupt failed", sid, exc)


class UserRegistry:
    """Thread-safe map of user_id -> UserState."""

    def __init__(self, opencode, settings, session_context=None):
        self._opencode = opencode
        self._settings = settings
        self._session_context = session_context
        self._users = {}
        self._lock = threading.Lock()

    def get(self, user_id):
        with self._lock:
            st = self._users.get(user_id)
            if st is None:
                st = UserState(
                    user_id,
                    self._opencode,
                    self._settings,
                    session_context=self._session_context,
                )
                self._users[user_id] = st
            return st

    def all(self):
        with self._lock:
            return list(self._users.values())

    def cleanup_once(self):
        now = time.time()
        for st in self.all():
            with st.lock:
                if (
                    not st.busy
                    and st.oc_session
                    and (now - st.last_used) > self._settings.session_ttl
                ):
                    st.drop_session()

    def cleanup_loop(self):
        while True:
            time.sleep(self._settings.cleanup_interval)
            self.cleanup_once()


class ProcessedRequestTracker:
    """Remember session_id:message_id pairs for 10 minutes."""

    TTL = 600

    def __init__(self):
        self._seen = {}
        self._lock = threading.Lock()

    def already_processed(self, key):
        now = time.time()
        with self._lock:
            for k, ts in list(self._seen.items()):
                if now - ts > self.TTL:
                    self._seen.pop(k, None)
            if key in self._seen:
                return True
            self._seen[key] = now
            return False
