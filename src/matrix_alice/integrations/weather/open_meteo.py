"""Weather from Open-Meteo: free for personal use, no key.

Only the city name is sent to it. Answers are kept for a quarter of an hour.
"""

from __future__ import annotations

import threading
import time
from urllib.parse import urlencode

from ...observability import log

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
KEEP_SEC = 900.0
FAILED_KEEP_SEC = 60.0
TIMEOUT_SEC = 5.0
HOURS = 5

# WMO codes -> (icon, Russian, English).
_CODES = (
    ((0,), "☀️", "Ясно", "Clear"),
    ((1,), "🌤", "Почти ясно", "Mostly clear"),
    ((2,), "⛅️", "Переменная облачность", "Partly cloudy"),
    ((3,), "☁️", "Пасмурно", "Overcast"),
    ((45, 48), "🌫", "Туман", "Fog"),
    ((51, 53, 55, 56, 57), "🌦", "Морось", "Drizzle"),
    ((61, 63, 65, 66, 67, 80, 81, 82), "🌧", "Дождь", "Rain"),
    ((71, 73, 75, 77, 85, 86), "🌨", "Снег", "Snow"),
    ((95, 96, 97, 99), "⛈", "Гроза", "Thunderstorm"),
)


def describe(code, language: str, *, night: bool = False) -> tuple[str, str]:
    """``(icon, words)`` for a weather code."""
    for codes, icon, russian, english in _CODES:
        if code in codes:
            if night and codes[0] in (0, 1):
                icon = "🌙"
            return icon, english if language == "en" else russian
    return "🌡", ""


class OpenMeteo:
    def __init__(self, http, *, clock=time.monotonic):
        self.http = http
        self.clock = clock
        self._places: dict[str, tuple] = {}
        self._kept: dict[tuple, tuple] = {}
        self._lock = threading.Lock()

    def _get(self, url: str, params: dict) -> dict:
        response = self.http.request(
            "GET", f"{url}?{urlencode(params)}", timeout=TIMEOUT_SEC
        )
        if response.status != 200:
            raise RuntimeError(f"weather service answered {response.status}")
        return response.json()

    def _place(self, city: str, language: str) -> tuple | None:
        """``(name, latitude, longitude)``, None for a city it doesn't know."""
        key = f"{language}:{city.casefold()}"
        if key not in self._places:
            found = self._get(
                GEOCODE_URL, {"name": city, "count": 1, "language": language}
            ).get("results")
            if not found:
                return None
            place = found[0]
            self._places[key] = (place["name"], place["latitude"], place["longitude"])
        return self._places[key]

    def forecast(self, city: str, language: str = "ru") -> dict | None:
        """Now, the next hours and tomorrow; None when it cannot be told."""
        city = " ".join(str(city or "").split())[:80]
        if not city:
            return None
        key = (city.casefold(), language)
        with self._lock:
            kept = self._kept.get(key)
        if kept and self.clock() < kept[0]:
            return kept[1]
        try:
            result = self._fetch(city, language)
        except Exception as exc:
            log("weather failed", type(exc).__name__, str(exc)[:160])
            result = None
        keep = KEEP_SEC if result else FAILED_KEEP_SEC
        with self._lock:
            self._kept[key] = (self.clock() + keep, result)
        return result

    def _fetch(self, city: str, language: str) -> dict | None:
        place = self._place(city, language)
        if place is None:
            return None
        name, latitude, longitude = place
        data = self._get(
            FORECAST_URL,
            {
                "latitude": latitude,
                "longitude": longitude,
                "current": "temperature_2m,weather_code,is_day,apparent_temperature,"
                "relative_humidity_2m,wind_speed_10m",
                "hourly": "temperature_2m,weather_code,is_day",
                "daily": "temperature_2m_max,temperature_2m_min,weather_code,sunrise,sunset",
                "wind_speed_unit": "ms",
                "forecast_days": 7,
                "timezone": "auto",
            },
        )
        current, hourly, daily = data["current"], data["hourly"], data["daily"]
        # Local ISO times compare as text; the first hour after the current one.
        now = str(current["time"])[:13]
        start = next(
            (i for i, at in enumerate(hourly["time"]) if str(at)[:13] > now),
            len(hourly["time"]),
        )
        highs = daily.get("temperature_2m_max") or []
        lows = daily.get("temperature_2m_min") or []
        codes = daily.get("weather_code") or []

        def day(index: int) -> dict:
            return {
                "high": round(highs[index]),
                "low": round(lows[index]),
                "code": codes[index],
            }

        def rounded(key: str):
            value = current.get(key)
            return None if value is None else round(value)

        def clock(key: str) -> str:
            values = daily.get(key) or [""]
            return str(values[0] or "")[11:16]

        dates = daily.get("time") or []
        light = hourly.get("is_day") or []

        return {
            "city": name,
            "temp": round(current["temperature_2m"]),
            "code": current["weather_code"],
            "night": not current.get("is_day", 1),
            "hours": [
                (
                    str(hourly["time"][i])[11:16],
                    hourly["weather_code"][i],
                    round(hourly["temperature_2m"][i]),
                )
                for i in range(start, min(start + HOURS, len(hourly["time"])))
            ],
            "today": day(0),
            "tomorrow": day(1),
            # The rest is for the Mini App, which has room for more.
            "feels": rounded("apparent_temperature"),
            "humidity": rounded("relative_humidity_2m"),
            "wind": rounded("wind_speed_10m"),
            "sunrise": clock("sunrise"),
            "sunset": clock("sunset"),
            "day_hours": [
                (
                    str(hourly["time"][i])[11:16],
                    hourly["weather_code"][i],
                    round(hourly["temperature_2m"][i]),
                    not (light[i] if i < len(light) else 1),
                )
                for i in range(start, min(start + 24, len(hourly["time"])))
            ],
            "days": [
                {"date": str(dates[i]), **day(i)}
                for i in range(min(7, len(dates), len(highs), len(lows), len(codes)))
            ],
        }


def city_from_timezone(name: str) -> str:
    """"Europe/Moscow" -> "Moscow", "" for a zone that names no place."""
    text = str(name or "")
    if "/" not in text or text.startswith("Etc/"):
        return ""
    return text.rsplit("/", 1)[1].replace("_", " ")


def summary(forecast: dict, language: str) -> str:
    """One paragraph for the agent and the text screen."""
    icon, words = describe(forecast["code"], language, night=forecast["night"])
    today, tomorrow = forecast["today"], forecast["tomorrow"]
    later = ", ".join(
        f"{at} {describe(code, language)[0]} {temp:+d}°"
        for at, code, temp in forecast["hours"]
    )
    after = describe(tomorrow["code"], language)[1].lower()
    if language == "en":
        return (
            f"{forecast['city']}: {icon} {forecast['temp']:+d}°, {words.lower()}. "
            f"Today {today['low']:+d}…{today['high']:+d}°.\nNext hours: {later}.\n"
            f"Tomorrow {tomorrow['low']:+d}…{tomorrow['high']:+d}°, {after}."
        )
    return (
        f"{forecast['city']}: {icon} {forecast['temp']:+d}°, {words.lower()}. "
        f"Сегодня {today['low']:+d}…{today['high']:+d}°.\nДальше: {later}.\n"
        f"Завтра {tomorrow['low']:+d}…{tomorrow['high']:+d}°, {after}."
    )
