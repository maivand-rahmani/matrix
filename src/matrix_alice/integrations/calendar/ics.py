"""The little of iCalendar (RFC 5545) that reading and adding events needs."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ...core.preferences.model import timezone_from_name


@dataclass(frozen=True)
class Event:
    title: str
    start: datetime
    end: datetime | None = None
    place: str = ""
    all_day: bool = False
    repeats: bool = False


def _unescape(value: str) -> str:
    return re.sub(
        r"\\(.)", lambda m: "\n" if m.group(1) in "nN" else m.group(1), value
    )


def _escape(value: str) -> str:
    value = value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return value.replace("\r", "").replace("\n", "\\n")


def _lines(text: str) -> list[str]:
    # Long lines are folded: a continuation starts with a space or a tab.
    return re.sub(r"\r?\n[ \t]", "", text).splitlines()


def _moment(value: str, params: dict, default_tz) -> tuple[datetime, bool]:
    if params.get("VALUE") == "DATE" or len(value) == 8:
        return datetime.strptime(value, "%Y%m%d").replace(tzinfo=default_tz), True
    if value.endswith("Z"):
        moment = datetime.strptime(value, "%Y%m%dT%H%M%SZ")
        return moment.replace(tzinfo=timezone.utc), False
    zone = params.get("TZID", "").strip('"')
    tz = timezone_from_name(zone) if zone else None
    return datetime.strptime(value, "%Y%m%dT%H%M%S").replace(
        tzinfo=tz or default_tz
    ), False


def parse_events(text: str, default_tz) -> list[Event]:
    events: list[Event] = []
    fields: dict | None = None
    nested = 0  # alarms inside an event have their own fields
    for line in _lines(text):
        if line == "BEGIN:VEVENT":
            fields, nested = {}, 0
            continue
        if fields is None:
            continue
        if line.startswith("BEGIN:"):
            nested += 1
        elif line.startswith("END:") and line != "END:VEVENT":
            nested -= 1
        elif line == "END:VEVENT":
            event = _event(fields, default_tz)
            if event is not None:
                events.append(event)
            fields = None
        elif not nested and ":" in line:
            head, value = line.split(":", 1)
            name, *rest = head.split(";")
            params = dict(item.split("=", 1) for item in rest if "=" in item)
            fields[name.upper()] = (value, params)
    return events


def _event(fields: dict, default_tz) -> Event | None:
    if "DTSTART" not in fields:
        return None
    try:
        start, all_day = _moment(*fields["DTSTART"], default_tz)
        end = _moment(*fields["DTEND"], default_tz)[0] if "DTEND" in fields else None
    except ValueError:
        return None
    return Event(
        title=_unescape(fields.get("SUMMARY", ("", {}))[0]).strip() or "(без названия)",
        start=start,
        end=end,
        place=_unescape(fields.get("LOCATION", ("", {}))[0]).strip(),
        all_day=all_day,
        repeats="RRULE" in fields,
    )


def _utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def build_event(uid: str, title: str, start: datetime, minutes: int, place: str) -> str:
    """One event without guests, so nobody gets an invitation."""
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//matrix-alice//agent//RU",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{_utc(datetime.now(timezone.utc))}",
        f"DTSTART:{_utc(start)}",
        f"DTEND:{_utc(start + timedelta(minutes=minutes))}",
        f"SUMMARY:{_escape(title)}",
    ]
    if place:
        lines.append(f"LOCATION:{_escape(place)}")
    lines += ["END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(lines) + "\r\n"
