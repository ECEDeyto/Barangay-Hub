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


def _open_meteo(url, lat, lon, timeout):
    """Primary source. Raises on any failure; the caller decides what to do next."""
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


UA = "BarangayRequestHub/1.0 (INTE301 student project; github.com/ECEDeyto/Barangay-Hub)"


def _met_no(url, lat, lon, timeout):
    """Backup source: MET Norway Locationforecast (free, no key, needs an identifying User-Agent)."""
    resp = requests.get(url, timeout=timeout, headers={"User-Agent": UA},
                        params={"lat": round(float(lat), 4), "lon": round(float(lon), 4)})
    if resp.status_code != 200 or len(resp.content) > 400_000:
        raise ValueError(f"HTTP {resp.status_code}")
    first = resp.json()["properties"]["timeseries"][0]
    det = first["data"]["instant"]["details"]
    nxt = first["data"].get("next_1_hours") or first["data"].get("next_6_hours") or {}
    symbol = str(nxt.get("summary", {}).get("symbol_code", "")).split("_")[0]
    rain = (nxt.get("details") or {}).get("precipitation_amount", 0)
    text = {"clearsky": "Clear sky", "fair": "Mainly clear", "partlycloudy": "Partly cloudy",
            "cloudy": "Overcast", "fog": "Fog", "lightrain": "Light rain", "rain": "Rain",
            "heavyrain": "Heavy rain", "lightrainshowers": "Light rain showers",
            "rainshowers": "Rain showers", "heavyrainshowers": "Heavy rain showers",
            "rainandthunder": "Thunderstorm", "lightrainandthunder": "Thunderstorm",
            "heavyrainandthunder": "Thunderstorm", "rainshowersandthunder": "Thunderstorm"}
    return {"temperature_c": _num(det["air_temperature"], -60, 60),
            "precipitation_mm": _num(rain, 0, 500),
            "wind_kmh": round(_num(det["wind_speed"], 0, 120) * 3.6, 1),
            "summary": text.get(symbol, symbol.capitalize() or "Unknown"),
            "observed_at": str(first.get("time", ""))[:25],
            "source": "met.no"}


def fetch_current(url, lat, lon, timeout=5, backup_url=None):
    """Return a small validated dict, or None when every source fails or answers badly."""
    sources = [("open-meteo", _open_meteo, url)]
    if backup_url:
        sources.append(("met.no", _met_no, backup_url))
    for name, fn, u in sources:
        try:
            return fn(u, lat, lon, timeout)
        except Exception as exc:  # noqa: BLE001 - the integration must never break the app
            log.warning("weather lookup failed (%s): %s: %s", name, type(exc).__name__, str(exc)[:120])
    return None


class CachedWeather:
    """Keeps the last good answer for a few minutes (polite to the free API)."""

    def __init__(self, fetch, ttl=600):
        self.fetch, self.ttl = fetch, ttl
        self.value, self.at, self.retry_at = None, 0.0, 0.0
        self.lock = threading.Lock()

    def get(self):
        with self.lock:
            if self.value is not None and time.monotonic() - self.at < self.ttl:
                return self.value
            if time.monotonic() < self.retry_at:
                return self.value  # a source just failed: do not hammer it
            fresh = self.fetch()
            if fresh is not None:
                self.value, self.at = fresh, time.monotonic()
                return fresh
            self.retry_at = time.monotonic() + min(60, self.ttl)
            return self.value  # stale copy is better than nothing
