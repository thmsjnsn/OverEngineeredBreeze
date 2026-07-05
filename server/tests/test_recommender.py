"""Scenario tests for the rule engine: hot day, humid evening, cool night
pre-cool, smoggy evening, sensor outage."""

import json
import time
from datetime import datetime, timedelta

from breeze import db
from breeze.config import HouseConfig
from breeze.recommender import Advice, Conditions, evaluate, persist
from breeze.weather import Forecast, HourPoint

HOUSE = HouseConfig.model_validate({
    "site": {"latitude": 52.37, "longitude": 4.90},
    "rooms": [
        {"id": "living", "name": "Living room", "floor": 0},
        {"id": "bedroom", "name": "Bedroom", "floor": 1},
    ],
    "windows": [
        {"id": "living_s", "room": "living", "orientation": "S", "height": "low", "size": "large"},
        {"id": "bedroom_n", "room": "bedroom", "orientation": "N", "height": "high", "size": "medium"},
    ],
    "nodes": [
        {"id": "n-living", "location": "living"},
        {"id": "n-bedroom", "location": "bedroom"},
        {"id": "n-out", "location": "outdoor", "sensor": "bme688"},
    ],
})


def forecast(now: datetime, tomorrow_max: float, wind_from: float = 315.0) -> Forecast:
    hours = [
        HourPoint(time=now + timedelta(hours=i), temp_c=20.0, rh=60.0,
                  wind_speed_kmh=10.0, wind_from_deg=wind_from)
        for i in range(0, 6)
    ]
    tomorrow_noon = (now + timedelta(days=1)).replace(hour=14, minute=0)
    hours.append(HourPoint(time=tomorrow_noon, temp_c=tomorrow_max, rh=35.0,
                           wind_speed_kmh=12.0, wind_from_deg=wind_from))
    return Forecast(hours=hours, fetched_at=time.time())


def conditions(**overrides) -> Conditions:
    base = dict(
        room_temp={"living": 26.5, "bedroom": 25.5},
        room_rh={"living": 45.0, "bedroom": 48.0},
        outdoor_temp=20.0,
        outdoor_rh=50.0,
        outdoor_gas_ohm=None,
    )
    base.update(overrides)
    return Conditions(**base)


def actions_by_window(advice: Advice) -> dict[str, str]:
    return {a.window_id: a.action for a in advice.actions}


AFTERNOON = datetime(2026, 7, 5, 15, 0)
NIGHT = datetime(2026, 7, 5, 23, 0)


def test_hot_inside_cool_outside_opens_windows():
    advice = evaluate(HOUSE, conditions(), forecast(AFTERNOON, 25), now=AFTERNOON)
    acts = actions_by_window(advice)
    assert acts.get("living_s") == "open"
    assert acts.get("bedroom_n") == "open"
    assert any("cooler" in r for r in advice.reasons)


def test_humid_outdoor_air_keeps_windows_closed():
    # 24 °C but 95 % RH outside vs 26.5 °C / 45 % inside → enthalpy says no
    advice = evaluate(HOUSE, conditions(outdoor_temp=24.0, outdoor_rh=95.0),
                      forecast(AFTERNOON, 25), now=AFTERNOON)
    acts = actions_by_window(advice)
    assert "open" not in acts.values()
    assert acts.get("living_s") == "close"


def test_comfortable_room_gets_no_advice():
    advice = evaluate(HOUSE, conditions(room_temp={"living": 22.0, "bedroom": 21.5}),
                      forecast(AFTERNOON, 25), now=AFTERNOON)
    assert advice.is_empty


def test_night_precool_before_hot_day():
    cond = conditions(room_temp={"living": 23.5, "bedroom": 23.0},  # below target!
                      outdoor_temp=17.0)
    advice = evaluate(HOUSE, cond, forecast(NIGHT, 31.0), now=NIGHT)
    acts = actions_by_window(advice)
    assert acts.get("living_s") == "open" and acts.get("bedroom_n") == "open"
    assert any("pre-cool" in r for r in advice.reasons)


def test_no_precool_when_tomorrow_is_mild():
    cond = conditions(room_temp={"living": 23.5, "bedroom": 23.0}, outdoor_temp=17.0)
    advice = evaluate(HOUSE, cond, forecast(NIGHT, 24.0), now=NIGHT)
    assert advice.is_empty


def test_no_precool_during_the_day():
    cond = conditions(room_temp={"living": 23.5, "bedroom": 23.0}, outdoor_temp=17.0)
    advice = evaluate(HOUSE, cond, forecast(AFTERNOON, 31.0), now=AFTERNOON)
    assert advice.is_empty


def test_smog_gate_overrides_cooling():
    cond = conditions(outdoor_gas_ohm=20_000.0)  # hot inside, cool outside, but smoggy
    advice = evaluate(HOUSE, cond, forecast(AFTERNOON, 25),
                      gas_baseline=50_000.0, now=AFTERNOON)
    acts = actions_by_window(advice)
    assert "open" not in acts.values()
    assert acts.get("living_s") == "close"
    assert any("air quality" in r for r in advice.reasons)


def test_normal_gas_reading_does_not_trigger_gate():
    cond = conditions(outdoor_gas_ohm=48_000.0)
    advice = evaluate(HOUSE, cond, forecast(AFTERNOON, 25),
                      gas_baseline=50_000.0, now=AFTERNOON)
    assert "open" in actions_by_window(advice).values()


def test_no_outdoor_reading_means_no_advice():
    advice = evaluate(HOUSE, conditions(outdoor_temp=None, outdoor_rh=None),
                      forecast(AFTERNOON, 25), now=AFTERNOON)
    assert advice.is_empty
    assert any("cannot advise" in r for r in advice.reasons)


def test_persist_roundtrip_and_supersede(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    first = evaluate(HOUSE, conditions(), forecast(AFTERNOON, 25), now=AFTERNOON)
    rec1 = persist(conn, first)
    rec2 = persist(conn, first)
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM recommendations").fetchall()}
    assert rows[rec1]["status"] == "superseded"
    assert rows[rec2]["status"] == "active"
    actions = json.loads(rows[rec2]["actions"])
    assert {"window_id": "living_s", "action": "open"} in actions
