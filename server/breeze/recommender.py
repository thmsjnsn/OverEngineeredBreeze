"""Rule-based recommender: turns latest sensor readings + forecast into
"open/close these windows" advice with human-readable reasons.

Rules (in order):
  1. Air-quality gate — outdoor BME688 gas resistance far below its own
     24 h baseline means bad outdoor air: suppress all "open" advice.
  2. Per-room open/close by *enthalpy* comparison (not raw temperature).
  3. Night pre-cool — tomorrow forecast hot → flush the house tonight even
     if rooms are already at the comfort target.
  4. Cross-ventilation — add a partner window on an opposing façade,
     preferring windward/leeward alignment, or a high outlet when calm.

The ML layer (M5) will replace rule 2/3's ranking with a learned per-room
thermal model; the gate and geometry stay.

Run once:  python -m breeze.recommender --db ../data/breeze.db --config ../config/house.yaml
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import statistics
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from . import db, physics
from .config import OUTDOOR, HouseConfig, Window, load_house
from .weather import Forecast, fetch_forecast

log = logging.getLogger("breeze.recommender")

# gas resistance below this fraction of the 24h median = anomalously bad air
GAS_BAD_FRACTION = 0.6
# readings older than this are stale and unusable for advice
MAX_READING_AGE = timedelta(minutes=30)


@dataclass
class Action:
    window_id: str
    action: str  # "open" | "close"


@dataclass
class Advice:
    actions: list[Action] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.actions


@dataclass
class Conditions:
    """Snapshot of current, non-stale sensor state."""
    room_temp: dict[str, float]
    room_rh: dict[str, float]
    outdoor_temp: Optional[float]
    outdoor_rh: Optional[float]
    outdoor_gas_ohm: Optional[float]
    pressure_hpa: float = 1013.25


def read_conditions(conn: sqlite3.Connection, house: HouseConfig,
                    now: Optional[datetime] = None) -> Conditions:
    now = now or datetime.now(timezone.utc)
    latest = db.latest_readings(conn)
    node_loc = {n.id: n.location for n in house.nodes}

    def fresh(row) -> bool:
        try:
            age = now - datetime.fromisoformat(row["ts"])
        except ValueError:
            return False
        return age <= MAX_READING_AGE

    room_t: dict[str, list[float]] = {}
    room_h: dict[str, list[float]] = {}
    out_t: list[float] = []
    out_h: list[float] = []
    out_gas: list[float] = []
    pressures: list[float] = []

    for node_id, row in latest.items():
        loc = node_loc.get(node_id)
        if loc is None or not fresh(row):
            continue
        if row["pressure_hpa"] is not None:
            pressures.append(row["pressure_hpa"])
        if loc == OUTDOOR:
            if row["temp_c"] is not None:
                out_t.append(row["temp_c"])
            if row["rh"] is not None:
                out_h.append(row["rh"])
            if row["gas_ohm"] is not None:
                out_gas.append(row["gas_ohm"])
        else:
            if row["temp_c"] is not None:
                room_t.setdefault(loc, []).append(row["temp_c"])
            if row["rh"] is not None:
                room_h.setdefault(loc, []).append(row["rh"])

    mean = lambda xs: sum(xs) / len(xs)
    return Conditions(
        room_temp={r: mean(v) for r, v in room_t.items()},
        room_rh={r: mean(v) for r, v in room_h.items()},
        outdoor_temp=mean(out_t) if out_t else None,
        outdoor_rh=mean(out_h) if out_h else None,
        outdoor_gas_ohm=mean(out_gas) if out_gas else None,
        pressure_hpa=mean(pressures) if pressures else 1013.25,
    )


def outdoor_gas_baseline(conn: sqlite3.Connection, house: HouseConfig,
                         now: Optional[datetime] = None) -> Optional[float]:
    """Median outdoor gas resistance over the trailing 24 h."""
    outdoor_ids = [n.id for n in house.outdoor_nodes]
    if not outdoor_ids:
        return None
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(hours=24)).isoformat(timespec="seconds")
    marks = ",".join("?" * len(outdoor_ids))
    rows = conn.execute(
        f"SELECT gas_ohm FROM readings WHERE node_id IN ({marks}) "
        f"AND ts >= ? AND gas_ohm IS NOT NULL", (*outdoor_ids, since),
    ).fetchall()
    values = [r["gas_ohm"] for r in rows]
    return statistics.median(values) if len(values) >= 10 else None


def _cross_vent_partner(house: HouseConfig, open_windows: list[Window],
                        wind_from_deg: Optional[float]) -> Optional[tuple[Window, str]]:
    """Pick one extra window on an opposing façade to create a flow path."""
    open_ids = {w.id for w in open_windows}
    candidates = [
        w for w in house.windows
        if w.id not in open_ids
        and any(physics.are_opposing(w.orientation, o.orientation) for o in open_windows)
    ]
    if not candidates:
        return None
    if wind_from_deg is not None:
        # if an already-open window is windward, a leeward (opposing) outlet is ideal
        for w in candidates:
            if any(physics.faces_wind(o.orientation, wind_from_deg) for o in open_windows):
                return w, f"cross-ventilation outlet opposite the windward side ({w.orientation} façade)"
    # calm air: prefer a high outlet for stack effect
    high = [w for w in candidates if w.height == "high"]
    if high:
        return high[0], f"stack-effect outlet: warm air exits high ({high[0].id})"
    return candidates[0], f"cross-ventilation: opposing façade ({candidates[0].orientation})"


def evaluate(house: HouseConfig, cond: Conditions, forecast: Optional[Forecast],
             gas_baseline: Optional[float] = None,
             now: Optional[datetime] = None) -> Advice:
    """Pure decision logic — everything it needs is passed in."""
    now = now or datetime.now()
    advice = Advice()
    comfort = house.comfort

    if cond.outdoor_temp is None or cond.outdoor_rh is None:
        advice.reasons.append("no fresh outdoor reading — cannot advise")
        return advice

    # --- rule 1: air-quality gate -------------------------------------------
    air_ok = True
    if (cond.outdoor_gas_ohm is not None and gas_baseline
            and cond.outdoor_gas_ohm < GAS_BAD_FRACTION * gas_baseline):
        air_ok = False
        advice.reasons.append(
            f"outdoor air quality is poor right now (gas resistance "
            f"{cond.outdoor_gas_ohm / 1000:.0f} kΩ vs ~{gas_baseline / 1000:.0f} kΩ "
            f"normal) — keeping windows closed despite temperatures")

    # --- rule 2: per-room enthalpy comparison --------------------------------
    rooms_to_open: list[str] = []
    rooms_to_close: list[str] = []
    for room_id, t_in in cond.room_temp.items():
        rh_in = cond.room_rh.get(room_id, 50.0)
        gain = physics.cooling_potential_kj_kg(
            t_in, rh_in, cond.outdoor_temp, cond.outdoor_rh, cond.pressure_hpa)
        if air_ok and t_in > comfort.target_c and gain >= comfort.min_gain_kj_kg:
            rooms_to_open.append(room_id)
            advice.reasons.append(
                f"{house.room(room_id).name}: {t_in:.1f} °C inside, outside air is "
                f"effectively {gain:.1f} °C-equivalent cooler "
                f"({cond.outdoor_temp:.1f} °C / {cond.outdoor_rh:.0f}% RH)")
        elif gain <= 0:
            rooms_to_close.append(room_id)

    # --- rule 3: night pre-cool ----------------------------------------------
    night_flush = False
    if forecast and air_ok and not rooms_to_open:
        tomorrow_max = forecast.tomorrow_max(now.date())
        is_night = now.hour >= 21 or now.hour < 7
        indoor_min = min(cond.room_temp.values(), default=None)
        if (tomorrow_max is not None and tomorrow_max >= comfort.hot_day_c
                and is_night and indoor_min is not None
                and cond.outdoor_temp < indoor_min - 1.0):
            night_flush = True
            rooms_to_open = list(cond.room_temp.keys())
            advice.reasons.append(
                f"night pre-cool: tomorrow is forecast to reach {tomorrow_max:.0f} °C — "
                f"flush the house with {cond.outdoor_temp:.1f} °C night air so the "
                f"walls soak up less heat tomorrow")

    # --- assemble actions -----------------------------------------------------
    if air_ok and rooms_to_open:
        open_windows = [w for w in house.windows if w.room in rooms_to_open]
        for w in open_windows:
            advice.actions.append(Action(w.id, "open"))
        wind = None
        if forecast:
            point = forecast.at(now.replace(tzinfo=None))
            wind = point.wind_from_deg if point else None
        partner = _cross_vent_partner(house, open_windows, wind)
        if partner and not night_flush:
            window, reason = partner
            advice.actions.append(Action(window.id, "open"))
            advice.reasons.append(reason)
    elif not air_ok:
        rooms_to_close = list(cond.room_temp.keys())

    for room_id in rooms_to_close:
        for w in house.windows:
            if w.room == room_id and all(a.window_id != w.id for a in advice.actions):
                advice.actions.append(Action(w.id, "close"))
    if rooms_to_close and air_ok:
        advice.reasons.append(
            f"outdoor air ({cond.outdoor_temp:.1f} °C / {cond.outdoor_rh:.0f}% RH) no "
            f"longer helps — close up to keep the cool in")

    return advice


def persist(conn: sqlite3.Connection, advice: Advice) -> Optional[int]:
    """Store advice; supersede previous active recommendations. No-op when empty."""
    conn.execute("UPDATE recommendations SET status = 'superseded' WHERE status = 'active'")
    rec_id = None
    if not advice.is_empty:
        cur = conn.execute(
            "INSERT INTO recommendations (ts, actions, reasons) VALUES (?, ?, ?)",
            (db.utcnow_iso(),
             json.dumps([a.__dict__ for a in advice.actions]),
             json.dumps(advice.reasons)),
        )
        rec_id = cur.lastrowid
    conn.commit()
    return rec_id


def run_once(house: HouseConfig, conn: sqlite3.Connection,
             cache_path: str | None = None) -> Advice:
    cond = read_conditions(conn, house)
    try:
        forecast = fetch_forecast(house.site, cache_path=cache_path)
    except Exception:
        log.exception("forecast unavailable, advising from sensors only")
        forecast = None
    advice = evaluate(house, cond, forecast, outdoor_gas_baseline(conn, house))
    persist(conn, advice)
    return advice


def _print_advice(advice: Advice) -> None:
    # Windows consoles often default to cp1252, which can't encode Ω/°;
    # degrade gracefully instead of crashing the loop.
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout.reconfigure(errors="replace")
    if advice.is_empty:
        print("No action needed.")
    else:
        for a in advice.actions:
            print(f"  {a.action.upper():5s} {a.window_id}")
    for r in advice.reasons:
        print(f"  • {r}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="data/breeze.db")
    ap.add_argument("--config", default="config/house.yaml")
    ap.add_argument("--forecast-cache", default="data/forecast_cache.json")
    ap.add_argument("--loop", type=int, metavar="SECONDS", default=None,
                    help="re-evaluate every N seconds instead of once "
                         "(prod uses a systemd timer; this is for dev)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO)

    house = load_house(args.config)
    conn = db.connect(args.db)

    while True:
        advice = run_once(house, conn, args.forecast_cache)
        _print_advice(advice)
        if args.loop is None:
            break
        time.sleep(args.loop)


if __name__ == "__main__":
    main()
