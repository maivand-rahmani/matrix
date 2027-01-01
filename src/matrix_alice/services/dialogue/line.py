"""A direct line to the agent through the speaker.

A skill only speaks when it is spoken to, and the microphone closes after a few
quiet seconds. While the line is open the server calls back through the station
(«скажи <skill> связь»), so the skill can say what is new, read on, and listen
again. It is the same route late answers already take.
"""

from __future__ import annotations

import threading

from ...observability import log

PING_WORD = "связь"
ON_PHRASES = {
    "прямая линия", "прямую линию", "включи прямую линию", "открой прямую линию",
    "оставайся на связи", "будь на связи",
}
OFF_PHRASES = {
    "выключи прямую линию", "закрой прямую линию", "закрой линию",
    "обычный разговор",
}
# On an open line only these hang up; a «спасибо» does not.
EXIT_PHRASES = {
    "выход", "выйти", "закончить", "закончи", "завершить", "закрой", "закрыть",
    "пока", "до свидания", "хватит", "отбой", "хватит на сегодня",
}
THANKS_PHRASES = {
    "спасибо", "благодарю", "это все", "все спасибо", "спасибо это все",
    "спасибо все",
}
# How fast Alice talks, to guess when she has finished.
SPEAK_CPS = 13.0
PART_GAP_SEC = 1.0
# One piece of a long answer; the rest follows on the next ring.
PART_CHARS = 700
MAX_PARTS = 8
RESEND_SEC = 2.0


class _Call:
    def __init__(self):
        self.on = None  # None: the configured default
        self.timer = None
        self.turn = 0  # a ring from an older turn is dropped
        self.parts: list[str] = []
        self.listens = 0
        self.waits = 0


class Line:
    def __init__(self, settings, send, *, timer=threading.Timer):
        """``send(command)`` makes the station hear ``command``."""
        self.settings = settings
        self.send = send
        # Set to the delivery service: what it last sent to the speaker.
        self.delivery = None
        self._timer = timer
        self._calls: dict[str, _Call] = {}
        self._lock = threading.RLock()

    def _call(self, user_id: str) -> _Call:
        call = self._calls.get(user_id)
        if call is None:
            call = self._calls[user_id] = _Call()
            self._refill(call)
        return call

    def _refill(self, call: _Call) -> None:
        call.listens = max(0, int(self.settings.line_listen_rounds))
        call.waits = max(0, int(self.settings.line_wait_rounds))

    def _silence(self, call: _Call) -> None:
        call.turn += 1
        if call.timer is not None:
            call.timer.cancel()
            call.timer = None

    def command(self) -> str:
        name = str(self.settings.skill_name or "").split(",")[0].strip()
        return f"скажи {name or 'ии агенту'} {PING_WORD}"

    # -- the state of the line ---------------------------------------------

    def is_on(self, user_id: str) -> bool:
        with self._lock:
            call = self._call(user_id)
            return bool(self.settings.alice_line if call.on is None else call.on)

    def set(self, user_id: str, on: bool | None) -> None:
        """Open (True), refuse (False) or go back to the default (None)."""
        with self._lock:
            call = self._call(user_id)
            call.on = on
            self.hang_up(user_id)

    def hang_up(self, user_id: str) -> None:
        """Stop ringing and forget what was left to read."""
        with self._lock:
            call = self._call(user_id)
            self._silence(call)
            call.parts = []

    def heard(self, user_id: str) -> None:
        """The person spoke: what was planned no longer holds."""
        with self._lock:
            self.hang_up(user_id)
            self._refill(self._call(user_id))

    def echo(self, plain: str) -> bool:
        """True if these are our own words to the speaker coming back.

        The command is then sent again, once the skill has been left.
        """
        take = getattr(self.delivery, "take_sent", None)
        command = take(plain) if callable(take) else ""
        if not command:
            return False
        timer = self._timer(
            RESEND_SEC, self.delivery.command, args=(command,), kwargs={"note": False}
        )
        timer.daemon = True
        timer.start()
        return True

    # -- long answers ------------------------------------------------------

    def keep(self, user_id: str, parts: list[str]) -> None:
        with self._lock:
            self._call(user_id).parts = list(parts)[: MAX_PARTS - 1]

    def next_part(self, user_id: str) -> str:
        with self._lock:
            call = self._call(user_id)
            return call.parts.pop(0) if call.parts else ""

    # -- ringing -----------------------------------------------------------

    def after(self, user_id: str, spoken: str, *, busy: bool = False) -> None:
        """Plan the next ring once ``spoken`` has been said."""
        with self._lock:
            if not self.is_on(user_id):
                return
            call = self._call(user_id)
            self._silence(call)
            seconds = len(spoken or "") / SPEAK_CPS
            if call.parts:
                seconds += PART_GAP_SEC
            elif busy:
                if call.waits <= 0:
                    return
                call.waits -= 1
                seconds += float(self.settings.line_progress_sec)
            else:
                if call.listens <= 0:
                    return
                call.listens -= 1
                seconds += float(self.settings.line_listen_sec)
            turn = call.turn
            call.timer = self._timer(seconds, self._ring, args=(user_id, turn))
            call.timer.daemon = True
            call.timer.start()

    def _ring(self, user_id: str, turn: int) -> None:
        with self._lock:
            if self._call(user_id).turn != turn:
                return
        self.ring_now(user_id)

    def ring_now(self, user_id: str) -> bool:
        """Call the skill back at once; False if the station did not take it."""
        with self._lock:
            self._silence(self._call(user_id))
        try:
            return bool(self.send(self.command()))
        except Exception as exc:
            log("line ring failed", type(exc).__name__, str(exc)[:160])
            return False
