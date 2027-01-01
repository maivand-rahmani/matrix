import unittest
from datetime import datetime, timedelta, timezone

from matrix_alice.integrations.calendar import CalDavCalendar, CalendarError
from matrix_alice.integrations.calendar.ics import build_event, parse_events
from matrix_alice.integrations.http.pool import HttpResponse

MSK = timezone(timedelta(hours=3))


def multistatus(*responses):
    body = (
        '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" '
        'xmlns:c="urn:ietf:params:xml:ns:caldav">' + "".join(responses) + "</d:multistatus>"
    )
    return HttpResponse(207, {}, body.encode())


def entry(href, inner):
    return (
        f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{inner}"
        "</d:prop></d:propstat></d:response>"
    )


EVENT = (
    "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART:20270601T060000Z\r\n"
    "DTEND:20270601T070000Z\r\nSUMMARY:Зубной\\, осмотр и длинное\r\n  название\r\n"
    "BEGIN:VALARM\r\nSUMMARY:не то\r\nEND:VALARM\r\nEND:VEVENT\r\nEND:VCALENDAR"
)


class FakePool:
    def __init__(self):
        self.calls = []

    def request(self, method, url, headers=None, body=None):
        self.calls.append((method, url, headers, (body or b"").decode()))
        text = self.calls[-1][3]
        if method == "PROPFIND" and "current-user-principal" in text:
            return multistatus(
                entry("/", "<d:current-user-principal><d:href>/me/</d:href></d:current-user-principal>")
            )
        if method == "PROPFIND" and "calendar-home-set" in text:
            return multistatus(
                entry("/me/", "<c:calendar-home-set><d:href>/cals/</d:href></c:calendar-home-set>")
            )
        if method == "PROPFIND":
            if url.endswith("/cals/"):
                return multistatus(
                    entry("/cals/", "<d:resourcetype><d:collection/></d:resourcetype>"),
                    entry(
                        "/cals/events/",
                        "<d:resourcetype><c:calendar/></d:resourcetype>"
                        '<c:supported-calendar-component-set><c:comp name="VEVENT"/>'
                        "</c:supported-calendar-component-set>",
                    ),
                )
            return multistatus(entry("/", "<d:resourcetype/>"))
        if method == "REPORT":
            return multistatus(
                entry("/cals/events/1.ics", f"<c:calendar-data>{EVENT}</c:calendar-data>")
            )
        return HttpResponse(201, {}, b"")


class CalDavTests(unittest.TestCase):
    def setUp(self):
        self.pool = FakePool()
        self.calendar = CalDavCalendar("https://dav.example.com", "me", "p", pool=self.pool)

    def test_finds_the_calendar_and_reads_events(self):
        start = datetime(2027, 6, 1, tzinfo=MSK)
        [event] = self.calendar.events(start, start + timedelta(days=1))
        self.assertEqual(event.title, "Зубной, осмотр и длинное название")
        self.assertEqual(event.start.astimezone(MSK).hour, 9)
        self.assertEqual(self.pool.calls[-1][1], "https://dav.example.com/cals/events/")

    def test_a_server_without_expand_is_asked_again_plainly(self):
        inner = self.pool.request

        def request(method, url, headers=None, body=None):
            if method == "REPORT" and b"expand" in body:
                return HttpResponse(501, {}, b"")
            return inner(method, url, headers, body)

        self.pool.request = request
        start = datetime(2027, 6, 1, tzinfo=MSK)
        self.assertEqual(len(self.calendar.events(start, start + timedelta(days=1))), 1)

    def test_add_writes_an_event_without_guests(self):
        self.calendar.add("Кофе; с Аней", datetime(2027, 6, 2, 15, tzinfo=MSK), 30)
        method, url, headers, body = self.pool.calls[-1]
        self.assertEqual(method, "PUT")
        self.assertTrue(url.startswith("https://dav.example.com/cals/events/"))
        self.assertEqual(headers["If-None-Match"], "*")
        self.assertIn("DTSTART:20270602T120000Z", body)
        self.assertIn("SUMMARY:Кофе\\; с Аней", body)
        self.assertNotIn("ATTENDEE", body)

    def test_password_never_follows_a_redirect_elsewhere(self):
        self.pool.request = lambda *a, **k: HttpResponse(
            302, {"location": "https://evil.example.net/"}, b""
        )
        with self.assertRaises(CalendarError):
            self.calendar.calendars()

    def test_written_event_reads_back(self):
        start = datetime(2027, 6, 2, 15, tzinfo=MSK)
        [event] = parse_events(build_event("u", "a,b\nc", start, 60, "дом"), MSK)
        self.assertEqual((event.title, event.place, event.start), ("a,b\nc", "дом", start))


if __name__ == "__main__":
    unittest.main()
