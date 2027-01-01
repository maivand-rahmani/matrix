"""Read-only IMAP access: list and read mail, without marking it as read.

Works with any provider that gives an app password (Gmail, Yandex, iCloud).
Nothing here sends, moves or deletes mail.
"""

from __future__ import annotations

import imaplib
from contextlib import contextmanager
from email import policy
from email.parser import BytesParser

from ..web.fetch import html_to_text

MAX_LIST = 20
MAX_FETCH_BYTES = 200_000
MAX_BODY_CHARS = 6000


def _parse(raw: bytes):
    return BytesParser(policy=policy.default).parsebytes(raw or b"")


def _header(message, name: str) -> str:
    return " ".join(str(message.get(name, "") or "").split())


def _body_text(message) -> str:
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except (LookupError, ValueError):  # unknown or broken encoding
        text = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
    if part.get_content_type() == "text/html":
        text = html_to_text(text, "")
    return text.strip()[:MAX_BODY_CHARS]


class Mailbox:
    def __init__(
        self,
        host: str,
        user: str,
        password: str,
        *,
        port: int = 993,
        timeout: float = 20.0,
        factory=imaplib.IMAP4_SSL,
    ):
        self.host = (host or "").strip()
        self.user = (user or "").strip()
        self.password = password or ""
        self.port = int(port or 993)
        self.timeout = timeout
        self.factory = factory

    @property
    def available(self) -> bool:
        return bool(self.host and self.user and self.password)

    @contextmanager
    def _inbox(self):
        connection = self.factory(self.host, self.port, timeout=self.timeout)
        try:
            connection.login(self.user, self.password)
            # Read-only: looking at a letter must not mark it as read.
            status, _ = connection.select("INBOX", readonly=True)
            if status != "OK":
                raise RuntimeError("cannot open the inbox")
            yield connection
        finally:
            try:
                connection.logout()
            except Exception:
                pass

    def check(self) -> None:
        """Raise if signing in does not work."""
        with self._inbox():
            pass

    def list(self, *, query: str = "", unread: bool = False, limit: int = 10):
        """Newest letters first: ``{id, sender, subject, date}``."""
        limit = max(1, min(int(limit or 10), MAX_LIST))
        criteria = ["UNSEEN"] if unread else []
        with self._inbox() as connection:
            if query.strip():
                # A literal, so any language and any characters are safe.
                connection.literal = query.strip().encode("utf-8")
                status, data = connection.uid(
                    "SEARCH", "CHARSET", "UTF-8", *criteria, "TEXT"
                )
            else:
                status, data = connection.uid("SEARCH", *(criteria or ["ALL"]))
            if status != "OK":
                raise RuntimeError("mail search failed")
            ids = (data[0] or b"").split()[-limit:]
            letters = []
            for uid in reversed(ids):
                message = _parse(
                    self._fetch(
                        connection, uid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])"
                    )
                )
                letters.append(
                    {
                        "id": uid.decode(),
                        "sender": _header(message, "From"),
                        "subject": _header(message, "Subject"),
                        "date": _header(message, "Date"),
                    }
                )
            return letters

    def read(self, uid) -> dict | None:
        uid = str(uid or "").strip()
        if not uid.isdigit():
            return None
        with self._inbox() as connection:
            raw = self._fetch(
                connection, uid.encode(), f"(BODY.PEEK[]<0.{MAX_FETCH_BYTES}>)"
            )
        if not raw:
            return None
        message = _parse(raw)
        return {
            "sender": _header(message, "From"),
            "subject": _header(message, "Subject"),
            "date": _header(message, "Date"),
            "body": _body_text(message),
        }

    @staticmethod
    def _fetch(connection, uid: bytes, what: str) -> bytes:
        status, data = connection.uid("FETCH", uid, what)
        if status != "OK":
            return b""
        for item in data or []:
            if isinstance(item, tuple) and len(item) > 1:
                return item[1]
        return b""
