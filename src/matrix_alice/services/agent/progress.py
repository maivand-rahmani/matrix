"""Background progress polling for a running agent task."""

from __future__ import annotations

import time

from ...core.dialogue.answers import PROGRESS_STALLED_REPLY, STILL_WORKING_FALLBACK
from ...core.agent.progress import describe_progress
from ...observability import log


class ProgressReporter:
    """Polls OpenCode messages and reports short spoken progress updates."""

    def __init__(self, opencode, delivery, settings):
        self.opencode = opencode
        self.delivery = delivery
        self.settings = settings

    def run(self, st, sid, command, done, inline_claimed):
        # Give the inline webhook window time to finish before speaking on the speaker.
        if inline_claimed.wait(self.settings.progress_start_delay):
            return
        last = ""
        last_tts = 0.0
        tick = 0
        while not done.wait(self.settings.progress_poll):
            if st.cancel or inline_claimed.is_set():
                return
            tick += 1
            try:
                messages = self.opencode.list_messages(
                    sid, limit=30, order="desc", timeout=30
                )
                status = describe_progress(
                    messages, command, self.settings.second_ssh
                )
            except Exception as exc:
                log("progress poll failed", exc)
                status = st.last_progress or STILL_WORKING_FALLBACK
            if tick >= 4 and status == last:
                status = PROGRESS_STALLED_REPLY
            last = status
            st.last_progress = status
            log("progress", status)
            # Push mode speaks progress; dialog mode speaks the answer through the skill.
            # Background tasks update progress silently without speaking it.
            if (
                not getattr(st, "silent_progress", False)
                and not st.dialog_mode
                and time.time() - last_tts >= self.settings.progress_interval
            ):
                self.delivery.tts(status)
                last_tts = time.time()
