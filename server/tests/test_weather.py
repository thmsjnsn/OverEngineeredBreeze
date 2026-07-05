import json
from datetime import datetime

from breeze.weather import Forecast, HourPoint, parse_forecast

FIXTURE = {
    "hourly": {
        "time": ["2026-07-05T22:00", "2026-07-05T23:00",
                 "2026-07-06T14:00", "2026-07-06T15:00"],
        "temperature_2m": [19.5, 18.2, 29.8, 31.2],
        "relative_humidity_2m": [70, 74, 40, 38],
        "wind_speed_10m": [10.1, 8.5, 14.0, 15.2],
        "wind_direction_10m": [310, 315, 200, 210],
    }
}


def test_parse_forecast():
    fc = parse_forecast(FIXTURE, fetched_at=123.0)
    assert len(fc.hours) == 4
    assert fc.hours[0].temp_c == 19.5
    assert fc.hours[0].wind_from_deg == 310
    assert fc.fetched_at == 123.0


def test_at_returns_nearest_hour():
    fc = parse_forecast(FIXTURE)
    point = fc.at(datetime(2026, 7, 5, 22, 20))
    assert point is not None and point.temp_c == 19.5
    # far outside forecast range → None
    assert fc.at(datetime(2026, 8, 1, 12, 0)) is None


def test_tomorrow_max():
    fc = parse_forecast(FIXTURE)
    assert fc.tomorrow_max(datetime(2026, 7, 5).date()) == 31.2
    assert fc.tomorrow_max(datetime(2026, 7, 6).date()) is None  # no day-after data


def test_parse_skips_null_entries():
    broken = json.loads(json.dumps(FIXTURE))
    broken["hourly"]["temperature_2m"][1] = None
    fc = parse_forecast(broken)
    assert len(fc.hours) == 3
