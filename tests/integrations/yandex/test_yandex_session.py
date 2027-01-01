import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from matrix_alice.integrations.yandex import quasar as yandex_quasar
from matrix_alice.integrations.yandex.quasar import YandexQuasar


class FakeCookies:
    def __init__(self, items=None):
        self.items = list(items or [])

    def set(self, name, value, domain="", path="/"):
        self.items.append(
            SimpleNamespace(name=name, value=value, domain=domain, path=path)
        )

    def __iter__(self):
        return iter(self.items)

    def __len__(self):
        return len(self.items)


class FakeResponse:
    def __init__(self, status=200, body=b"", json_data=None):
        self.status_code = status
        self.content = body
        self._json = json_data

    @property
    def text(self):
        return self.content.decode("utf-8", errors="replace")

    def json(self):
        if self._json is not None:
            return self._json
        return json.loads(self.text)


class FakeSession:
    def __init__(self, cookie_items=None, responses=None):
        self.headers = {}
        self.cookies = FakeCookies(cookie_items)
        self.responses = responses or {}
        self.urls = []

    def get(self, url, timeout=10, **kwargs):
        self.urls.append(url)
        response = self.responses.get(url)
        if isinstance(response, Exception):
            raise response
        return response or FakeResponse(404, b"null")


class FakeRequests:
    def __init__(self, session):
        self.session = session

    def Session(self):
        return self.session


class YandexSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.session_path = root / "session.json"
        self.token_path = root / "token"
        self.token_path.write_text("token", encoding="utf-8")
        self._old_requests = yandex_quasar.requests

    def tearDown(self):
        yandex_quasar.requests = self._old_requests
        self.tmp.cleanup()

    def make_client(self, session):
        yandex_quasar.requests = FakeRequests(session)
        return YandexQuasar(
            token="token",
            station_id="station-1",
            session_path=str(self.session_path),
            token_path=str(self.token_path),
        )

    def test_loads_device_csrf_and_skips_proactive_login_and_devices(self):
        data = {
            "cookies": [{"name": "_yasc", "value": "x", "domain": ".yandex.ru", "path": "/"}],
            "csrf": "csrf-token",
            "device": {
                "id": "dev-1",
                "item_type": "device",
                "name": "Station",
                "platform_id": "station-1",
            },
        }
        self.session_path.write_text(json.dumps(data), encoding="utf-8")
        session = FakeSession()
        client = self.make_client(session)
        client._login_token = lambda: (_ for _ in ()).throw(
            AssertionError("unexpected login")
        )
        client._ensure_session()
        self.assertEqual(client._csrf_token(), "csrf-token")
        self.assertEqual(client.find_station()["id"], "dev-1")
        self.assertEqual(session.urls, [])

    def test_csrf_fetches_from_iot_fallback_and_persists_device(self):
        self.session_path.write_text(
            json.dumps(
                {
                    "cookies": [{"name": "_yasc", "value": "x", "domain": ".yandex.ru", "path": "/"}],
                    "csrf": None,
                    "device": {"id": "dev-1", "item_type": "device"},
                }
            ),
            encoding="utf-8",
        )
        session = FakeSession(
            responses={
                "https://yandex.ru/iot": FakeResponse(
                    200, b'<html>"csrfToken2":"new-token"</html>'
                )
            }
        )
        client = self.make_client(session)
        self.assertEqual(client._csrf_token(), "new-token")
        self.assertEqual(session.urls, ["https://yandex.ru/iot"])
        saved = json.loads(self.session_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["csrf"], "new-token")
        self.assertEqual(saved["device"]["id"], "dev-1")

    def test_csrf_failure_sets_cooldown(self):
        self.session_path.write_text(
            json.dumps(
                {
                    "cookies": [{"name": "_yasc", "value": "x", "domain": ".yandex.ru", "path": "/"}],
                    "csrf": None,
                }
            ),
            encoding="utf-8",
        )
        session = FakeSession()
        client = self.make_client(session)
        with self.assertRaises(yandex_quasar.YandexError):
            client._csrf_token()
        self.assertEqual(
            session.urls,
            ["https://yandex.ru/iot", "https://yandex.ru/quasar"],
        )
        with self.assertRaises(yandex_quasar.YandexError):
            client._csrf_token()
        self.assertEqual(len(session.urls), 2)


if __name__ == "__main__":
    unittest.main()
