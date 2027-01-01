"""Answer and progress delivery through Yandex Station and Telegram."""

from __future__ import annotations

import hashlib
import threading
import time

from ...core.dialogue.commands import normalize_command
from ...core.text.processing import shorten_for_voice
from ...observability import log

# Short poll while the inline webhook may claim the answer (0.2 seconds).
SENT_KEEP_SEC = 15.0
INLINE_CLAIM_WAIT_STEPS = 4
INLINE_CLAIM_WAIT_INTERVAL = 0.05


class DeliveryService:
    """Speaks text, triggers answer pickup and routes answers to Telegram."""

    def __init__(
        self,
        yandex,
        settings,
        telegram=None,
        preferences=None,
        notifications=None,
        outbox=None,
    ):
        self.yandex = yandex
        self.settings = settings
        self.telegram = telegram
        self.preferences = preferences
        self.notifications = notifications
        if outbox is not None and not bool(
            getattr(settings, "delivery_outbox_enabled", True)
        ):
            outbox = None
        self.outbox = outbox
        # Commands sent to the speaker lately, to know them if they come back.
        self._sent: dict[str, tuple[str, float]] = {}
        self._tts_lock = threading.Lock()
        self._tts_last = {"text": "", "ts": 0.0}
        self._failed: list[tuple[str, str, int]] = []
        self._failed_lock = threading.Lock()
        self._outbox_lock = threading.Lock()
        self._retry_start_lock = threading.Lock()
        self._retry_stop = threading.Event()
        self._retry_thread: threading.Thread | None = None

    # -- channels -------------------------------------------------------

    @property
    def _telegram_channel(self):
        if self.telegram is not None:
            return self.telegram
        return getattr(self.notifications, "telegram", None)

    @property
    def _telegram_available(self) -> bool:
        channel = self._telegram_channel
        if channel is None:
            return False
        return bool(getattr(channel, "available", True))

    @property
    def _yandex_available(self) -> bool:
        return self.yandex is not None and bool(
            getattr(self.yandex, "available", False)
        )

    def _send_telegram(
        self, user_id, text, buttons=None, parse_mode=None, payload=None
    ) -> bool:
        channel = self._telegram_channel
        if channel is None:
            return False
        opts = {}
        if buttons is not None:
            opts["buttons"] = buttons
        if parse_mode is not None:
            opts["parse_mode"] = parse_mode
        if isinstance(payload, dict) and "disable_notification" in payload:
            opts["disable_notification"] = bool(
                payload.get("disable_notification")
            )
        try:
            sender = getattr(channel, "send", None)
            if callable(sender):
                return bool(sender(user_id, text, **opts))
            alt = getattr(channel, "send_message", None)
            if callable(alt):
                return bool(alt(user_id, text, **opts))
            if callable(channel):
                try:
                    return bool(channel(user_id, text, **opts))
                except TypeError:
                    return bool(channel(text))
            return False
        except Exception as exc:
            log("telegram delivery failed", type(exc).__name__, str(exc)[:200])
            return False

    def _preferences_flags(self, user_id):
        prefer_telegram = False
        quiet = False
        if self.preferences is not None:
            try:
                prefer_telegram = bool(self.preferences.prefer_telegram(user_id))
            except Exception as exc:
                log("preferences prefer_telegram failed", repr(exc))
            try:
                quiet = bool(self.preferences.is_quiet(user_id))
            except Exception as exc:
                log("preferences quiet failed", repr(exc))
        return prefer_telegram, quiet

    # -- Yandex paths ---------------------------------------------------

    def tts(self, text):
        """Speak text directly via Yandex Quasar phrase_action."""
        text = " ".join(text.split())[: self.settings.max_tts]
        if not text:
            return False
        now = time.time()
        with self._tts_lock:
            if text == self._tts_last["text"] and now - self._tts_last["ts"] < 10:
                log("TTS duplicate skipped", text[:120])
                return True
        if not self.yandex.available:
            log("TTS skipped: Yandex x-token is not configured")
            return False
        try:
            chunks = self.yandex.say(text)
            log("TTS", chunks, text[:120])
        except Exception as exc:
            log("TTS failed", exc)
            return False
        with self._tts_lock:
            self._tts_last["text"] = text
            self._tts_last["ts"] = time.time()
        return True

    def take_sent(self, plain: str) -> str:
        """The command just sent that reads as ``plain``, forgetting it."""
        command, at = self._sent.pop(plain, ("", 0.0))
        return command if time.time() - at < SENT_KEEP_SEC else ""

    def command(self, text, *, note: bool = True):
        """Send a text command to Alice via Yandex Quasar text_action."""
        if not self.yandex.available:
            log("Yandex command skipped: x-token is not configured")
            return False
        try:
            self.yandex.send_command(text)
            # Our own «скажи …» calls are meant for the skill.
            if note and not text.lower().startswith("скажи "):
                self._sent[normalize_command(text)] = (text, time.time())
            log("Yandex command", text[:120])
            return True
        except Exception as exc:
            log("Yandex command failed", exc)
            return False

    # -- delivery failure queue -----------------------------------------

    @staticmethod
    def _answer_dedupe_key(st, user_id, text) -> str:
        clean = " ".join(str(text or "").split())
        digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:24]
        user = str(user_id or "")
        job_id = str(getattr(st, "current_job_id", "") or "")
        if job_id:
            return f"answer:{user}:{job_id}:{digest}"
        last_used = getattr(st, "last_used", None)
        if last_used:
            try:
                return f"answer:{user}:{float(last_used):.3f}:{digest}"
            except (TypeError, ValueError):
                pass
        return f"answer:{user}:{digest}"

    def _queue_failed(self, user_id, text, dedupe_key=None):
        clean = str(text or "").strip()
        if not clean:
            return
        if dedupe_key is None:
            digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:24]
            dedupe_key = f"delivery:{str(user_id or '')}:{digest}"
        if self.outbox is not None:
            try:
                self.outbox.enqueue(
                    "telegram",
                    str(user_id or ""),
                    clean,
                    dedupe_key=dedupe_key,
                )
                log("delivery failure queued to outbox", str(user_id or ""), clean[:120])
                return
            except Exception as exc:
                log("outbox enqueue failed", repr(exc))
        with self._failed_lock:
            self._failed.append((str(user_id or ""), clean, 0))

    def _fallback_after_tts_failure(
        self, user_id, answer, dedupe_key=None
    ) -> bool:
        if self._telegram_available and self._send_telegram(user_id, answer):
            log("answer delivered via Telegram fallback")
            return True
        self._queue_failed(user_id, answer, dedupe_key=dedupe_key)
        return False

    def _retry_in_memory_failed(self) -> int:
        with self._failed_lock:
            if not self._failed:
                return 0
            entries = list(self._failed)
            self._failed = []
        delivered = 0
        remaining: list[tuple[str, str, int]] = []
        for user_id, text, attempts in entries:
            ok = False
            if self._telegram_available:
                ok = self._send_telegram(user_id, text)
            if not ok and self._yandex_available:
                ok = self.tts(text)
            if ok:
                delivered += 1
            else:
                remaining.append((user_id, text, int(attempts) + 1))
        if remaining:
            with self._failed_lock:
                self._failed.extend(remaining)
        return delivered

    def _deliver_outbox_entry(self, entry: dict) -> tuple[bool, str]:
        channel_name = str(entry.get("channel") or "telegram").strip().lower()
        text = str(entry.get("text") or "")
        recipient = str(entry.get("recipient") or "")
        if not text.strip():
            return False, "empty text"
        if channel_name in ("telegram", "tg"):
            if self._telegram_channel is None:
                return False, "telegram not configured"
            if not self._telegram_available:
                return False, "telegram unavailable"
            ok = self._send_telegram(
                recipient,
                text,
                buttons=entry.get("buttons"),
                parse_mode=entry.get("parse_mode"),
                payload=entry.get("payload"),
            )
            return (True, "") if ok else (False, "telegram send failed")
        if channel_name == "yandex":
            ok = self.tts(text)
            return (True, "") if ok else (False, "yandex tts failed")
        return False, f"unsupported channel: {channel_name}"

    def retry_outbox(self, now=None, limit: int = 20) -> int:
        outbox = self.outbox
        if outbox is None:
            return 0
        try:
            batch = max(1, int(limit))
        except (TypeError, ValueError):
            batch = 20
        now_ts = time.time() if now is None else float(now)
        with self._outbox_lock:
            try:
                entries = outbox.pending_due(now_ts, limit=batch) or []
            except Exception as exc:
                log("outbox scan failed", repr(exc))
                return 0
            delivered = 0
            for entry in entries:
                if not isinstance(entry, dict) or entry.get("id") is None:
                    continue
                entry_id = int(entry["id"])
                try:
                    claimed = outbox.mark_sending(entry_id, now=now_ts)
                except Exception as exc:
                    log("outbox claim failed", entry_id, repr(exc))
                    continue
                if claimed is False:
                    continue
                ok, error = self._deliver_outbox_entry(entry)
                if ok:
                    try:
                        outbox.mark_delivered(entry_id, now=now_ts)
                    except Exception as exc:
                        log("outbox mark delivered failed", entry_id, repr(exc))
                        continue
                    delivered += 1
                    log("outbox entry delivered", entry_id)
                else:
                    try:
                        outbox.mark_failed(
                            entry_id, error, now=now_ts
                        )
                    except Exception as exc:
                        log("outbox mark failed error", entry_id, repr(exc))
                    log(
                        "outbox entry failed",
                        entry_id,
                        str(error)[:200],
                    )
            return delivered

    def retry_failed(self) -> int:
        delivered = self._retry_in_memory_failed()
        delivered += self.retry_outbox()
        return delivered

    @property
    def retry_worker_running(self) -> bool:
        thread = self._retry_thread
        return bool(thread is not None and thread.is_alive())

    def start_retry_worker(self, interval=None):
        with self._retry_start_lock:
            if self._retry_thread is not None and self._retry_thread.is_alive():
                return False
            if interval is None:
                interval = getattr(
                    self.settings,
                    "delivery_retry_interval",
                    getattr(
                        self.settings,
                        "delivery_outbox_retry_interval",
                        getattr(
                            self.settings,
                            "outbox_retry_interval",
                            30.0,
                        ),
                    ),
                )
            try:
                wait = max(0.05, float(interval))
            except (TypeError, ValueError):
                wait = 30.0
            self._retry_stop.clear()

            def loop():
                while not self._retry_stop.is_set():
                    try:
                        self.retry_failed()
                    except Exception as exc:
                        log("delivery retry failed", repr(exc))
                    if self._retry_stop.wait(wait):
                        break

            thread = threading.Thread(
                target=loop, name="delivery-retry", daemon=True
            )
            self._retry_thread = thread
            thread.start()
            return True

    def stop_retry_worker(self, timeout: float = 2.0):
        self._retry_stop.set()
        thread = self._retry_thread
        if (
            thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            try:
                wait = max(0.1, float(timeout))
            except (TypeError, ValueError):
                wait = 2.0
            thread.join(timeout=wait)
        self._retry_thread = None

    stop = stop_retry_worker

    # -- answer delivery -------------------------------------------------

    def deliver_answer_to_skill(self, st, answer, inline_claimed=None):
        """Dialog mode: ask the station to re-enter the skill, which speaks the
        stored answer in the skill's own chosen voice."""
        if not st.dialog_mode or st.closed:
            return
        # Let the short ack finish before triggering the answer request.
        time.sleep(self.settings.answer_trigger_delay)
        if inline_claimed is not None and inline_claimed.is_set():
            return
        if not st.dialog_mode or st.closed or st.busy:
            return
        if st.last_answer != answer:
            return
        if self.command(self.settings.answer_command):
            log("answer trigger sent", answer[:80])
            return
        # Fallback only when the station command fails: direct Yandex TTS,
        # then Telegram, then the retry queue.
        previous_ready = getattr(st, "answer_ready", True)
        st.answer_ready = False
        if self.tts(answer):
            return
        user_id = getattr(st, "user_id", "")
        dedupe_key = self._answer_dedupe_key(st, user_id, answer)
        if self._fallback_after_tts_failure(
            user_id, answer, dedupe_key=dedupe_key
        ):
            return
        st.answer_ready = previous_ready

    def _deliver_yandex(self, st, answer, inline_claimed):
        if getattr(st, "dialog_mode", True):
            threading.Thread(
                target=self.deliver_answer_to_skill,
                args=(st, answer, inline_claimed),
                daemon=True,
            ).start()
        elif inline_claimed is None or not inline_claimed.is_set():
            if not self.tts(answer):
                user_id = getattr(st, "user_id", "")
                self._fallback_after_tts_failure(
                    user_id,
                    answer,
                    dedupe_key=self._answer_dedupe_key(
                        st, user_id, answer
                    ),
                )

    def _deliver_telegram_only(self, st, answer, inline_claimed, user_id):
        if inline_claimed is not None:
            for _ in range(INLINE_CLAIM_WAIT_STEPS):
                if inline_claimed.is_set():
                    log("telegram delivery skipped: inline answer claimed")
                    return
                time.sleep(INLINE_CLAIM_WAIT_INTERVAL)
            if inline_claimed.is_set():
                return
        if self._send_telegram(user_id, answer):
            return
        log("telegram delivery failed, falling back to Yandex")
        if self._yandex_available:
            self._deliver_yandex(st, answer, inline_claimed)
        else:
            self._queue_failed(
                user_id,
                answer,
                dedupe_key=self._answer_dedupe_key(st, user_id, answer),
            )

    def deliver_answer(self, st, answer, inline_claimed):
        user_id = getattr(st, "user_id", "")
        transport = getattr(st, "transport", "yandex") or "yandex"
        force_telegram = bool(getattr(st, "force_telegram", False))
        prefer_telegram, quiet = self._preferences_flags(user_id)
        # A phone cannot be spoken to later, and the speaker is another device.
        telegram_only = self._telegram_available and (
            transport == "telegram"
            or bool(getattr(st, "on_phone", False))
            or force_telegram
            or prefer_telegram
            or quiet
        )

        if telegram_only:
            st.last_answer = answer
            st.answer_ready = True
            st.last_progress = ""
            threading.Thread(
                target=self._deliver_telegram_only,
                args=(st, answer, inline_claimed, user_id),
                daemon=True,
            ).start()
            return

        dedupe_key = self._answer_dedupe_key(st, user_id, answer)
        threshold = 0
        try:
            threshold = int(
                getattr(self.settings, "telegram_long_answer_threshold", 0) or 0
            )
        except (TypeError, ValueError):
            threshold = 0
        if (
            self._telegram_available
            and threshold > 0
            and len(answer) > threshold
        ):
            if self._send_telegram(user_id, answer):
                st.last_full_answer = answer
                summary = shorten_for_voice(answer, max_chars=400)
                if summary:
                    answer = summary
            else:
                log("long answer telegram send failed; keeping full voice answer")
                if self.outbox is not None:
                    self._queue_failed(
                        user_id, answer, dedupe_key=dedupe_key
                    )

        st.last_answer = answer
        st.answer_ready = True
        st.last_progress = ""
        if getattr(st, "dialog_mode", True):
            threading.Thread(
                target=self.deliver_answer_to_skill,
                args=(st, answer, inline_claimed),
                daemon=True,
            ).start()
        elif inline_claimed is None or not inline_claimed.is_set():
            if not self.tts(answer):
                self._fallback_after_tts_failure(
                    user_id, answer, dedupe_key=dedupe_key
                )
