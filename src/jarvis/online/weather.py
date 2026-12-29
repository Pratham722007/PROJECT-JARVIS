"""Weather from Open-Meteo: free, no account. Only the name of the place is sent."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

from jarvis.online.fetch import WEATHER_HOSTS, LookupFailed, fetch

_SKY = {
    0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "foggy",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle",
    57: "freezing drizzle", 61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain",
    67: "freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow",
    80: "light showers", 81: "showers", 82: "heavy showers", 85: "snow showers",
    86: "snow showers", 95: "thunderstorms", 96: "thunderstorms with hail",
    99: "thunderstorms with hail",
}


def _get(host: str, path: str, get: Callable[..., str], **params: Any) -> dict[str, Any]:
    try:
        data = json.loads(get(f"https://{host}{path}?{urlencode(params)}", WEATHER_HOSTS))
    except ValueError:
        raise LookupFailed("The weather service gave no clear answer.") from None
    return data if isinstance(data, dict) else {}


def weather(place: str, *, tomorrow: bool = False, get: Callable[..., str] = fetch) -> str:
    found = _get(
        "geocoding-api.open-meteo.com", "/v1/search", get, name=place, count=1, language="en",
    ).get("results")
    if not found:
        raise LookupFailed(f"I could not find a place called {place}.")
    try:
        spot = found[0]
        name = str(spot["name"])
        data = _get(
            "api.open-meteo.com", "/v1/forecast", get,
            latitude=spot["latitude"], longitude=spot["longitude"], timezone="auto",
            forecast_days=2, current="temperature_2m,weather_code",
            daily="weather_code,temperature_2m_max,temperature_2m_min,"
                  "precipitation_probability_max",
        )
        day, i = data["daily"], int(tomorrow)
        high, low = round(day["temperature_2m_max"][i]), round(day["temperature_2m_min"][i])
        rain = day["precipitation_probability_max"][i]
        chance = "" if rain is None else f" The chance of rain is {round(rain)} percent."
        if tomorrow:
            sky = _SKY.get(day["weather_code"][i], "")
            sky = f"{sky}, " if sky else ""
            return f"Tomorrow in {name}: {sky}{low} to {high} degrees.{chance}"
        now = data["current"]
        sky = _SKY.get(now["weather_code"], "")
        sky = f" and {sky}" if sky else ""
        return (
            f"It is {round(now['temperature_2m'])} degrees{sky} in {name}. "
            f"Today goes from {low} to {high}.{chance}"
        )
    except (KeyError, IndexError, TypeError, ValueError):
        raise LookupFailed("The weather service gave no clear answer.") from None
