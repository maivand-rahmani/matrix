"""CalDAV: read the user's events and add one.

Works with providers that accept an app password (Yandex, iCloud, Nextcloud,
Fastmail). Google Calendar requires OAuth and is not supported.
"""

from __future__ import annotations

import uuid
import xml.etree.ElementTree as ET
from base64 import b64encode
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit

from ..http import HttpConnectionPool
from .ics import Event, build_event, parse_events

DAV = "{DAV:}"
CAL = "{urn:ietf:params:xml:ns:caldav}"
MAX_REDIRECTS = 3

_PROPFIND = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
    "<d:prop>{}</d:prop></d:propfind>"
)
# Asks the server to list each date of a repeating event on its own.
_EXPAND = '<c:expand start="{start}" end="{end}"/>'
_QUERY = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
    "<d:prop><c:calendar-data>{expand}</c:calendar-data></d:prop>"
    '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
    '<c:time-range start="{start}" end="{end}"/>'
    "</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>"
)


class CalendarError(RuntimeError):
    pass


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class CalDavCalendar:
    def __init__(self, url: str, user: str, password: str, *, pool=None):
        self.url = (url or "").strip()
        self.user = (user or "").strip()
        self.password = password or ""
        self.pool = pool or HttpConnectionPool(default_timeout=20.0)
        self._calendars: list[str] = []

    @property
    def available(self) -> bool:
        return bool(self.url and self.user and self.password)

    def check(self) -> None:
        """Raise if signing in or finding a calendar does not work."""
        self.calendars()

    # -- protocol --------------------------------------------------------

    def _request(self, method: str, url: str, body: str, headers: dict):
        token = b64encode(f"{self.user}:{self.password}".encode()).decode()
        headers = {"Authorization": f"Basic {token}", **headers}
        for _ in range(MAX_REDIRECTS + 1):
            response = self.pool.request(
                method, url, headers=headers, body=body.encode("utf-8")
            )
            if response.status not in (301, 302, 307, 308):
                return response
            target = urljoin(url, response.headers.get("location", ""))
            # The password goes only to the server the user named.
            if urlsplit(target)[:2] != urlsplit(url)[:2]:
                raise CalendarError("календарь переадресует на другой сервер")
            url = target
        raise CalendarError("слишком много переадресаций")

    def _xml(self, method: str, url: str, body: str, depth: str):
        response = self._request(
            method,
            url,
            body,
            {"Depth": depth, "Content-Type": "application/xml; charset=utf-8"},
        )
        if response.status != 207:
            raise CalendarError(f"календарь ответил {response.status}")
        try:
            return ET.fromstring(response.body)
        except ET.ParseError as exc:
            raise CalendarError("непонятный ответ календаря") from exc

    def _href(self, url: str, prop: str, path: str) -> str:
        tree = self._xml("PROPFIND", url, _PROPFIND.format(prop), "0")
        node = tree.find(f".//{path}/{DAV}href")
        return urljoin(url, node.text.strip()) if node is not None and node.text else ""

    def calendars(self) -> list[str]:
        """Addresses of the calendars that hold events."""
        if self._calendars:
            return self._calendars
        found = self._event_calendars(self.url, "0")
        if not found:  # not a calendar itself: look for the user's calendars
            principal = self._href(
                self.url, "<d:current-user-principal/>", f"{DAV}current-user-principal"
            )
            home = self._href(
                principal or self.url,
                "<c:calendar-home-set/>",
                f"{CAL}calendar-home-set",
            )
            if home:
                found = self._event_calendars(home, "1")
        if not found:
            raise CalendarError("не нашла ни одного календаря по этому адресу")
        self._calendars = found
        return found

    def _event_calendars(self, url: str, depth: str) -> list[str]:
        tree = self._xml(
            "PROPFIND",
            url,
            _PROPFIND.format(
                "<d:resourcetype/><c:supported-calendar-component-set/>"
            ),
            depth,
        )
        found = []
        for response in tree.findall(f"{DAV}response"):
            if response.find(f".//{DAV}resourcetype/{CAL}calendar") is None:
                continue
            names = [
                node.get("name")
                for node in response.iter(f"{CAL}comp")
            ]
            href = response.findtext(f"{DAV}href", "").strip()
            if href and (not names or "VEVENT" in names):
                found.append(urljoin(url, href))
        return found

    # -- events ----------------------------------------------------------

    def events(self, start: datetime, end: datetime) -> list[Event]:
        """Events between two moments, from every calendar, earliest first."""
        span = {"start": _stamp(start), "end": _stamp(end)}
        events: list[Event] = []
        for calendar in self.calendars():
            try:
                query = _QUERY.format(expand=_EXPAND.format(**span), **span)
                tree = self._xml("REPORT", calendar, query, "1")
            except CalendarError:
                # Not every server can expand; repeats are then only marked.
                tree = self._xml(
                    "REPORT", calendar, _QUERY.format(expand="", **span), "1"
                )
            for node in tree.iter(f"{CAL}calendar-data"):
                events += parse_events(node.text or "", start.tzinfo)
        return sorted(events, key=lambda event: event.start)

    def add(self, title: str, start: datetime, minutes: int = 60, place: str = ""):
        """Put an event into the first calendar."""
        uid = f"{uuid.uuid4()}@matrix-alice"
        url = self.calendars()[0].rstrip("/") + f"/{uid}.ics"
        response = self._request(
            "PUT",
            url,
            build_event(uid, title, start, minutes, place),
            {"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"},
        )
        if response.status not in (200, 201, 204):
            raise CalendarError(f"календарь ответил {response.status}")
