"""Open-Meteo forecast client (free, keyless) with a small on-disk cache.

The recommender needs: hourly outdoor temp/RH (sanity + trend), wind speed and
direction (cross-ventilation pairing), and tomorrow's maximum (night pre-cool
decision).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import httpx

from .config import Site

API_URL = "https://api.open-meteo.com/v1/forecast"
HOURLY_VARS = "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m"
CACHE_TTL_S = 30 * 60


@dataclass
class HourPoint:
    time: datetime  # naive, in the site's local timezone (Open-Meteo "auto")
    temp_c: float
    rh: float
    wind_speed_kmh: float
    wind_from_deg: float


@dataclass
class Forecast:
    hours: list[HourPoint]
    fetched_at: float  # unix time

    def at(self, when: datetime) -> Optional[HourPoint]:
        """Nearest hour point within 90 minutes of `when` (local naive time)."""
        best = min(self.hours, key=lambda h: abs((h.time - when).total_seconds()),
                   default=None)
        if best and abs((best.time - when).total_seconds()) <= 5400:
            return best
        return None

    def max_temp_on(self, day: date) -> Optional[float]:
        temps = [h.temp_c for h in self.hours if h.time.date() == day]
        return max(temps) if temps else None

    def tomorrow_max(self, today: Optional[date] = None) -> Optional[float]:
        today = today or datetime.now().date()
        return self.max_temp_on(today + timedelta(days=1))


def parse_forecast(payload: dict, fetched_at: Optional[float] = None) -> Forecast:
    """Pure: Open-Meteo JSON → Forecast. Unit-testable with a fixture."""
    hourly = payload["hourly"]
    hours = [
        HourPoint(
            time=datetime.fromisoformat(t),
            temp_c=temp,
            rh=rh,
            wind_speed_kmh=ws,
            wind_from_deg=wd,
        )
        for t, temp, rh, ws, wd in zip(
            hourly["time"],
            hourly["temperature_2m"],
            hourly["relative_humidity_2m"],
            hourly["wind_speed_10m"],
            hourly["wind_direction_10m"],
        )
        if temp is not None
    ]
    return Forecast(hours=hours, fetched_at=fetched_at or time.time())


def fetch_forecast(site: Site, cache_path: str | Path | None = None,
                   ttl_s: int = CACHE_TTL_S) -> Forecast:
    """Fetch a 2-day hourly forecast, serving from cache when fresh.

    On network failure a stale cache (any age) is used rather than failing —
    yesterday's forecast beats no forecast for a running recommender.
    """
    cache = Path(cache_path) if cache_path else None

    if cache and cache.exists():
        cached = json.loads(cache.read_text(encoding="utf-8"))
        if time.time() - cached["fetched_at"] < ttl_s:
            return parse_forecast(cached["payload"], cached["fetched_at"])

    params = {
        "latitude": site.latitude,
        "longitude": site.longitude,
        "hourly": HOURLY_VARS,
        "timezone": site.timezone,
        "forecast_days": 2,
    }
    try:
        resp = httpx.get(API_URL, params=params, timeout=15)
        resp.raise_for_status()
        payload = resp.json()
    except (httpx.HTTPError, ValueError):
        if cache and cache.exists():  # stale fallback
            cached = json.loads(cache.read_text(encoding="utf-8"))
            return parse_forecast(cached["payload"], cached["fetched_at"])
        raise

    fetched_at = time.time()
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"fetched_at": fetched_at, "payload": payload}),
                         encoding="utf-8")
    return parse_forecast(payload, fetched_at)
