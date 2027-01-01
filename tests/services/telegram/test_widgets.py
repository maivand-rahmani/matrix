"""Screens sent as message widgets, driven the way a chat drives them."""

import json
import unittest
import zlib
from dataclasses import replace
from types import SimpleNamespace

from matrix_alice.core.telegram.models import TelegramContext
from matrix_alice.integrations.telegram.client import TelegramClient
from matrix_alice.integrations.weather.open_meteo import (
    OpenMeteo,
    city_from_timezone,
    summary,
)
from matrix_alice.services.telegram.service import (
    STRUCTURED_ALLOWED_UPDATES,
    parse_update,
)
from matrix_alice.services.telegram.widget_views import SCREENS, fit
from matrix_alice.services.telegram.widgets import page
from tests.services.telegram.test_router import FakeRouterClient, RouterFixture

FORECAST = {
    "city": "Казань",
    "temp": -7,
    "code": 71,
    "night": False,
    "hours": [("13:00", 71, -6), ("14:00", 3, -6), ("15:00", 0, -8)],
    "today": {"high": -5, "low": -11, "code": 71},
    "tomorrow": {"high": -2, "low": -9, "code": 3},
}


class WidgetClient(FakeRouterClient):
    def __init__(self):
        super().__init__()
        self.widgets = []
        self.answers = []
        self.saved = []
        self.broken = False

    def send_widget(self, chat_id, html, **kwargs):
        if self.broken:
            error = RuntimeError("Telegram sendWidget failed (404): Not Found")
            error.description = "Not Found"
            raise error
        self.widgets.append({"chat_id": chat_id, "html": html, **kwargs})
        return {"message_id": 30}

    def answer_widget_query(self, widget_query_id, data=None):
        self.answers.append((widget_query_id, data))
        return True

    def edit_message_widget_data(self, chat_id, message_id, *, chat_data):
        self.saved.append((chat_id, message_id, chat_data))
        return True


class FakeWeather:
    def __init__(self):
        self.asked = []
        self.answer = FORECAST

    def forecast(self, city, language="ru"):
        self.asked.append(city)
        return self.answer


class WidgetFixture(RouterFixture):
    def setUp(self):
        super().setUp()
        # Off by default: Telegram refuses widgets from ordinary bots.
        self.settings = replace(self.settings, telegram_widgets_enabled=True)
        self.router_client = WidgetClient()
        self.weather = FakeWeather()
        self.make_router()

    def make_router(self, **overrides):
        router = super().make_router(**overrides)
        router.weather = getattr(self, "weather", None)
        return router

    def tap(self, value, **overrides):
        """A tap inside the widget; returns the state the bot answered with."""
        ctx = self.ctx("", **overrides)
        ctx.kind = "widget_query"
        ctx.widget_query_id = "q1"
        ctx.widget_data = value
        reply = self.router.handle(ctx)
        self.assertTrue(reply.suppress_reply)
        data = self.router_client.answers[-1][1]
        return json.loads(data) if data else None

    def last_widget(self):
        return self.router_client.widgets[-1]


class WidgetScreenTests(WidgetFixture):
    def test_start_and_every_command_screen_arrive_as_widgets(self):
        self.assertTrue(self.cmd("/start", sender_name="Sam").suppress_reply)
        self.assertEqual(json.loads(self.last_widget()["chat_data"])["s"], "home")
        for command, screen in (
            ("/menu", "home"),
            ("/weather", "weather"),
            ("/today", "today"),
            ("/tasks", "todos"),
            ("/music", "speaker"),
            ("/jobs", "work"),
            ("/status", "server"),
        ):
            self.router_client.widgets.clear()
            self.assertTrue(self.cmd(command).suppress_reply, command)
            sent = self.last_widget()
            self.assertEqual(json.loads(sent["chat_data"])["s"], screen, command)
            self.assertTrue(sent["allow_queries"])
            self.assertTrue(sent["caption"])

    def test_the_owner_reaches_goals_from_the_home_widget(self):
        words = []
        self.router.console = SimpleNamespace(
            run=lambda line, **_who: words.append(line)
            or SimpleNamespace(text="Долгих целей нет.", buttons=[[("Открыть", "mx:goals:list")]])
        )
        buttons = [b[1] for row in self.tap("p:home")["r"] for b in row]
        self.assertIn("a:mx:goals", buttons)
        self.assertLessEqual(len(self.router_client.answers[-1][1].encode("utf-8")), 1024)
        self.tap("a:mx:goals")
        self.assertEqual(words, [["goals"]])

    def test_every_screen_fits_telegram_limits(self):
        for number in range(30):
            self.cmd(f"/tasks add очень длинное дело номер {number} с подробностями")
            self.memory_store.add_fact("tg:100", f"факт {number} " + "ж" * 80)
        self.jobs.recent_items = [
            {"id": str(n), "command": "проверить диск " * 5, "status": "done"}
            for n in range(9)
        ]
        for screen in SCREENS:
            state = self.tap(f"p:{screen}")
            text = self.router_client.answers[-1][1]
            self.assertLessEqual(len(text.encode("utf-8")), 1024, screen)
            self.assertIn(state["s"], (screen, "home"))
        html = page().encode("utf-8")
        self.assertLessEqual(len(html), 32768)
        self.assertLessEqual(len(zlib.compress(html, 9)), 4096)

    def test_a_tap_answers_and_saves_the_screen(self):
        state = self.tap("p:weather")
        self.assertEqual(state["h"][1], "Казань")
        self.assertEqual(state["h"][2], "-7°")
        self.assertEqual(len(state["t"]), 3)
        self.assertEqual(self.router_client.saved[-1][1], 10)

    def test_a_refresh_on_open_does_not_rewrite_the_message(self):
        self.tap("f:weather")
        self.assertEqual(self.router_client.saved, [])

    def test_buttons_act_and_redraw(self):
        self.cmd("/tasks add купить молоко")
        number = self.personal_store.list_todos("tg:100")[0]["id"]
        state = self.tap(f"a:td:{number}")
        self.assertEqual(state["s"], "todos")
        self.assertEqual(state["h"][2], "0")
        self.assertTrue(state["m"])
        self.assertEqual(self.personal_store.list_todos("tg:100"), [])

        state = self.tap("a:sp:next")
        self.assertEqual(state["s"], "speaker")
        self.assertEqual(len(self.speaker.commands), 1)

        state = self.tap("a:vo:on")
        self.assertEqual(self.agent_settings.values["voice_replies"], "on")

    def test_strangers_get_nothing(self):
        self.make_router(telegram_access_mode="open", telegram_allowed_user_ids="")
        stranger = dict(chat_id="555", user_id="555")
        self.assertIsNone(self.tap("p:today", **stranger))
        self.assertIsNone(self.tap("a:sp:up", **stranger))
        self.assertEqual(self.speaker.commands, [])
        self.cmd("/start", **stranger)
        self.assertEqual(self.router_client.widgets, [])

    def test_a_group_gets_text(self):
        reply = self.cmd("/menu", chat_id="-100", chat_type="group")
        self.assertFalse(reply.suppress_reply)
        self.assertEqual(self.router_client.widgets, [])

    def test_a_failed_send_falls_back_to_text(self):
        self.router_client.broken = True
        reply = self.cmd("/status")
        self.assertFalse(reply.suppress_reply)
        self.assertIn("Not Found", reply.text)
        for again in (self.cmd("/start"), self.callback("p:today")):
            self.assertIn("Not Found", again.text)

    def test_did_not_open_switches_the_chat_to_text_and_back(self):
        self.cmd("/status")
        button = self.last_widget()["reply_markup"]["inline_keyboard"][0][0]
        reply = self.callback(button["callback_data"])
        self.assertIn("set:widgets:on", [b[1] for row in reply.buttons for b in row])
        self.router_client.widgets.clear()
        home = self.cmd("/menu")
        self.assertIn("set:widgets:on", [b[1] for row in home.buttons for b in row])
        self.assertFalse(self.cmd("/today").suppress_reply)
        self.assertEqual(self.router_client.widgets, [])
        self.callback("set:widgets:on")
        self.assertTrue(self.cmd("/today").suppress_reply)

    def test_the_chosen_city_is_kept(self):
        self.cmd("/weather Казань")
        self.assertEqual(self.weather.asked[-1], "Казань")
        self.assertEqual(self.router.home_city("tg:100"), "Казань")

    def test_without_a_forecast_the_card_says_so(self):
        self.weather.answer = None
        state = self.tap("p:weather")
        self.assertIn("/weather", state["p"])
        self.assertNotIn("t", state)


class StateTests(unittest.TestCase):
    def test_fit_drops_list_rows_before_the_header(self):
        state = {
            "s": "todos",
            "h": ["green", "Дела", "9", "", "✅"],
            "l": [["", [["▫️", "дело " * 10, ""] for _ in range(40)]]],
        }
        fitted = json.loads(fit(state))
        self.assertEqual(fitted["h"], state["h"])
        self.assertTrue(fitted["l"][0][1])


class TransportTests(unittest.TestCase):
    def test_widget_queries_are_asked_for_and_read(self):
        self.assertIn("widget_query", STRUCTURED_ALLOWED_UPDATES)
        ctx = parse_update(
            {
                "update_id": 1,
                "widget_query": {
                    "id": "q9",
                    "from": {"id": 100, "first_name": "Sam", "language_code": "en"},
                    "chat": {"id": 100, "type": "private"},
                    "message_id": 5,
                    "data": "p:home",
                },
            }
        )
        self.assertIsInstance(ctx, TelegramContext)
        self.assertEqual(
            (ctx.kind, ctx.widget_query_id, ctx.widget_data, ctx.message_id),
            ("widget_query", "q9", "p:home", 5),
        )

    def test_oversized_widgets_never_leave(self):
        client = TelegramClient("1:token")
        with self.assertRaises(ValueError):
            client.send_widget(1, "x" * 40000)
        with self.assertRaises(ValueError):
            client.answer_widget_query("q", "ж" * 600)


class OpenMeteoTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        answers = {
            "geocoding": {"results": [{"name": "Казань", "latitude": 55.8, "longitude": 49.1}]},
            "forecast": {
                "current": {"time": "2027-01-01T12:15", "temperature_2m": -6.6,
                            "weather_code": 71, "is_day": 1},
                "hourly": {
                    "time": [f"2027-01-01T{h:02d}:00" for h in range(24)],
                    "temperature_2m": [-7.0] * 24,
                    "weather_code": [3] * 24,
                },
                "daily": {
                    "temperature_2m_max": [-5.2, -2.0],
                    "temperature_2m_min": [-11.4, -9.0],
                    "weather_code": [71, 3],
                },
            },
        }

        def request(method, url, **kwargs):
            self.calls.append(url)
            body = answers["geocoding" if "geocoding" in url else "forecast"]
            return SimpleNamespace(status=200, json=lambda: body)

        self.clock = [0.0]
        self.weather = OpenMeteo(SimpleNamespace(request=request), clock=lambda: self.clock[0])

    def test_reads_now_the_next_hours_and_tomorrow_and_keeps_it(self):
        found = self.weather.forecast("Казань")
        self.assertEqual((found["city"], found["temp"]), ("Казань", -7))
        self.assertEqual(found["hours"][0][0], "13:00")
        self.assertEqual(len(found["hours"]), 5)
        self.assertEqual(found["tomorrow"]["high"], -2)
        self.assertIn("Казань", summary(found, "ru"))
        self.weather.forecast("казань")
        self.assertEqual(len(self.calls), 2)
        self.clock[0] = 1000.0
        self.weather.forecast("Казань")
        self.assertEqual(len(self.calls), 3)

    def test_a_dead_service_is_not_hammered(self):
        def request(*args, **kwargs):
            self.calls.append("x")
            raise OSError("down")

        weather = OpenMeteo(SimpleNamespace(request=request), clock=lambda: 0.0)
        self.assertIsNone(weather.forecast("Казань"))
        self.assertIsNone(weather.forecast("Казань"))
        self.assertEqual(len(self.calls), 1)

    def test_city_from_timezone(self):
        self.assertEqual(city_from_timezone("America/New_York"), "New York")
        self.assertEqual(city_from_timezone("Etc/UTC"), "")
        self.assertEqual(city_from_timezone("UTC"), "")

    def test_extended_fields_default_when_the_response_is_older(self):
        found = self.weather.forecast("Казань")
        self.assertIsNone(found["feels"])
        self.assertIsNone(found["humidity"])
        self.assertIsNone(found["wind"])
        self.assertEqual((found["sunrise"], found["sunset"]), ("", ""))
        self.assertEqual(found["days"], [])
        self.assertEqual(len(found["day_hours"]), 11)
        self.assertTrue(all(not item[3] for item in found["day_hours"]))

    def test_extended_weather_fields_are_read_for_the_app(self):
        times = [
            f"2027-01-{day:02d}T{hour:02d}:00"
            for day in (1, 2, 3)
            for hour in range(24)
        ]
        daily_counts = 7
        extended = {
            "current": {
                "time": "2027-01-01T12:15",
                "temperature_2m": -6.6,
                "weather_code": 71,
                "is_day": 1,
                "apparent_temperature": -10.4,
                "relative_humidity_2m": 84,
                "wind_speed_10m": 5.6,
            },
            "hourly": {
                "time": times,
                "temperature_2m": [-7.0] * len(times),
                "weather_code": [3] * len(times),
                "is_day": [1 if 8 <= int(t[11:13]) < 20 else 0 for t in times],
            },
            "daily": {
                "time": [f"2027-01-{day:02d}" for day in range(1, 8)],
                "temperature_2m_max": [-5.2, -2.0, -1.0, 0.0, 1.0, 2.0, 3.0],
                "temperature_2m_min": [-11.4, -9.0, -8.0, -7.0, -6.0, -5.0, -4.0],
                "weather_code": [71, 3, 2, 1, 0, 45, 61],
                "sunrise": ["2027-01-01T08:12", "2027-01-02T08:11"],
                "sunset": ["2027-01-01T16:05", "2027-01-02T16:06"],
            },
        }
        urls = []
        geocoding = {
            "results": [{"name": "Казань", "latitude": 55.8, "longitude": 49.1}]
        }

        def request(method, url, **kwargs):
            urls.append(url)
            body = geocoding if "geocoding" in url else extended
            return SimpleNamespace(status=200, json=lambda: body)

        weather = OpenMeteo(
            SimpleNamespace(request=request), clock=lambda: 0.0
        )
        found = weather.forecast("Казань")
        self.assertEqual(found["feels"], -10)
        self.assertEqual(found["humidity"], 84)
        self.assertEqual(found["wind"], 6)
        self.assertEqual((found["sunrise"], found["sunset"]), ("08:12", "16:05"))
        self.assertEqual(len(found["day_hours"]), 24)
        self.assertEqual(found["day_hours"][0][0], "13:00")
        self.assertFalse(found["day_hours"][0][3])
        self.assertTrue(found["day_hours"][10][3])
        self.assertFalse(found["day_hours"][-1][3])
        self.assertEqual(len(found["days"]), 7)
        self.assertEqual(
            found["days"][0],
            {"date": "2027-01-01", "high": -5, "low": -11, "code": 71},
        )
        self.assertTrue(all(
            url.startswith((
                "https://api.open-meteo.com/",
                "https://geocoding-api.open-meteo.com/",
            ))
            for url in urls
        ))
        self.assertIn("forecast_days=7", urls[-1])
        self.assertIn("wind_speed_unit=ms", urls[-1])
        self.assertIn("apparent_temperature", urls[-1])
        self.assertIn("sunrise", urls[-1])


if __name__ == "__main__":
    unittest.main()
