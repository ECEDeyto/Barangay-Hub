"""Third-party integration: current weather from Open-Meteo (no API key needed)."""
import logging, math, threading, time

import requests

log = logging.getLogger("barangay.weather")

# WMO weather interpretation codes used by Open-Meteo
WMO = {0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
       45: "Fog", 48: "Rime fog", 51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
       61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain",
       67: "Heavy freezing rain", 71: "Light snow", 73: "Snow", 75: "Heavy snow",
       77: "Snow grains", 80: "Rain showers", 81: "Heavy rain showers",
       82: "Violent rain showers", 85: "Snow showers", 86: "Heavy snow showers",
       95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Severe thunderstorm with hail"}


def _num(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("not a number")
    if not math.isfinite(value) or not (low <= value <= high):
        raise ValueError("out of range")
    return float(value)


def fetch_current(url, lat, lon, timeout=5):
    """Return a small validated dict, or None when the service fails or answers badly."""
    try:
        resp = requests.get(url, timeout=timeout, params={
            "latitude": lat, "longitude": lon, "timezone": "Asia/Manila",
            "current": "temperature_2m,precipitation,weather_code,wind_speed_10m"})
        if resp.status_code != 200 or len(resp.content) > 50_000:
            raise ValueError(f"HTTP {resp.status_code}")
        cur = resp.json()["current"]
        code = int(_num(cur["weather_code"], 0, 99))
        return {"temperature_c": _num(cur["temperature_2m"], -60, 60),
                "precipitation_mm": _num(cur["precipitation"], 0, 500),
                "wind_kmh": _num(cur["wind_speed_10m"], 0, 400),
                "summary": WMO.get(code, "Unknown"),
                "observed_at": str(cur.get("time", ""))[:25],
                "source": "open-meteo.com"}
    except Exception as exc:  # noqa: BLE001 - the integration must never break the app
        log.warning("weather lookup failed: %s: %s", type(exc).__name__, str(exc)[:120])
        return None


class CachedWeather:
    """Keeps the last good answer for a few minutes (polite to the free API)."""

    def __init__(self, fetch, ttl=600):
        self.fetch, self.ttl = fetch, ttl
        self.value, self.at = None, 0.0
        self.lock = threading.Lock()

    def get(self):
        with self.lock:
            if self.value is not None and time.monotonic() - self.at < self.ttl:
                return self.value
            fresh = self.fetch()
            if fresh is not None:
                self.value, self.at = fresh, time.monotonic()
                return fresh
            return self.value  # stale copy is better than nothing
