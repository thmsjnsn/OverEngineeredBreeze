"""Web dashboard: current conditions, recommendation cards with
confirm/dismiss, node health, 24 h history charts.

Confirming a recommendation is the ML training signal: it writes the implied
window states (source='user') that the future thermal model learns from.

Run:  python -m breeze.web --db ../data/breeze.db --config ../config/house.yaml
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import db, recommender
from ..config import OUTDOOR, HouseConfig, load_house

HERE = Path(__file__).parent


def _age_str(ts_iso: Optional[str]) -> str:
    if not ts_iso:
        return "never"
    try:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(ts_iso)
    except ValueError:
        return "?"
    s = int(age.total_seconds())
    if s < 90:
        return f"{s}s ago"
    if s < 5400:
        return f"{s // 60}m ago"
    return f"{s // 3600}h ago"


def create_app(db_path: str, config_path: str,
               forecast_cache: Optional[str] = None) -> FastAPI:
    app = FastAPI(title="OverEngineeredBreeze")
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    house: HouseConfig = load_house(config_path)

    def conn() -> sqlite3.Connection:
        # one short-lived connection per request; WAL makes this cheap and safe
        return db.connect(db_path)

    # --- view data assembly ---------------------------------------------------

    def dashboard_context() -> dict:
        c = conn()
        try:
            latest = db.latest_readings(c)
            node_rows = {r["id"]: r for r in c.execute("SELECT * FROM nodes").fetchall()}
            win_states = db.current_window_states(c)

            rooms = []
            for room in house.rooms:
                node_ids = [n.id for n in house.nodes if n.location == room.id]
                temps = [latest[i]["temp_c"] for i in node_ids
                         if i in latest and latest[i]["temp_c"] is not None]
                rhs = [latest[i]["rh"] for i in node_ids
                       if i in latest and latest[i]["rh"] is not None]
                windows = []
                for w in house.windows:
                    if w.room != room.id:
                        continue
                    st = win_states.get(w.id)
                    windows.append({
                        "id": w.id, "label": w.name or w.id,
                        "orientation": w.orientation,
                        "state": st["state"] if st else "closed",
                        "state_age": _age_str(st["ts"]) if st else None,
                        "assumed": st is None,
                    })
                rooms.append({
                    "id": room.id, "name": room.name, "floor": room.floor,
                    "temp": sum(temps) / len(temps) if temps else None,
                    "rh": sum(rhs) / len(rhs) if rhs else None,
                    "windows": windows,
                    "has_sensor": bool(node_ids),
                })

            out_ids = [n.id for n in house.outdoor_nodes]
            out_t = [latest[i]["temp_c"] for i in out_ids
                     if i in latest and latest[i]["temp_c"] is not None]
            out_rh = [latest[i]["rh"] for i in out_ids
                      if i in latest and latest[i]["rh"] is not None]
            out_gas = [latest[i]["gas_ohm"] for i in out_ids
                       if i in latest and latest[i]["gas_ohm"] is not None]

            rec_row = c.execute(
                "SELECT * FROM recommendations WHERE status = 'active' "
                "ORDER BY id DESC LIMIT 1").fetchone()
            recommendation = None
            if rec_row:
                win_by_id = {w.id: w for w in house.windows}
                actions = []
                for a in json.loads(rec_row["actions"]):
                    w = win_by_id.get(a["window_id"])
                    actions.append({
                        "window_id": a["window_id"],
                        "action": a["action"],
                        "label": (w.name or w.id) if w else a["window_id"],
                        "room": house.room(w.room).name if w else "?",
                    })
                recommendation = {
                    "id": rec_row["id"],
                    "age": _age_str(rec_row["ts"]),
                    "actions": actions,
                    "reasons": json.loads(rec_row["reasons"]),
                }

            nodes = [{
                "id": n.id,
                "location": ("Outdoor" if n.location == OUTDOOR
                             else house.room(n.location).name),
                "sensor": n.sensor,
                "status": node_rows[n.id]["status"] if n.id in node_rows else "unknown",
                "last_seen": _age_str(node_rows[n.id]["last_seen"]) if n.id in node_rows else "never",
                "rssi": node_rows[n.id]["rssi"] if n.id in node_rows else None,
            } for n in house.nodes]

            return {
                "rooms": rooms,
                "outdoor": {
                    "temp": sum(out_t) / len(out_t) if out_t else None,
                    "rh": sum(out_rh) / len(out_rh) if out_rh else None,
                    "gas_kohm": (sum(out_gas) / len(out_gas)) / 1000 if out_gas else None,
                },
                "recommendation": recommendation,
                "nodes": nodes,
            }
        finally:
            c.close()

    # --- routes ---------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request):
        return templates.TemplateResponse(request, "dashboard.html", dashboard_context())

    @app.get("/partials/dashboard", response_class=HTMLResponse)
    def dashboard_partial(request: Request):
        return templates.TemplateResponse(request, "_dashboard.html", dashboard_context())

    @app.post("/recommendations/{rec_id}/confirm")
    def confirm(rec_id: int, request: Request):
        c = conn()
        try:
            row = c.execute("SELECT * FROM recommendations WHERE id = ?",
                            (rec_id,)).fetchone()
            if not row:
                raise HTTPException(404)
            # the training signal: user says the windows are now in this state
            for a in json.loads(row["actions"]):
                db.record_window_state(c, a["window_id"],
                                       "open" if a["action"] == "open" else "closed",
                                       source="user", confidence=1.0)
            c.execute("UPDATE recommendations SET status = 'confirmed' WHERE id = ?",
                      (rec_id,))
            c.commit()
        finally:
            c.close()
        return _after_action(request)

    @app.post("/recommendations/{rec_id}/dismiss")
    def dismiss(rec_id: int, request: Request):
        c = conn()
        try:
            c.execute("UPDATE recommendations SET status = 'dismissed' WHERE id = ?",
                      (rec_id,))
            c.commit()
        finally:
            c.close()
        return _after_action(request)

    @app.post("/windows/{window_id}/set/{state}")
    def set_window(window_id: str, state: str, request: Request):
        """Manual correction: 'I actually opened/closed this one.'"""
        if state not in ("open", "closed"):
            raise HTTPException(422)
        if all(w.id != window_id for w in house.windows):
            raise HTTPException(404)
        c = conn()
        try:
            db.record_window_state(c, window_id, state, source="user")
        finally:
            c.close()
        return _after_action(request)

    @app.post("/recommendations/refresh")
    def refresh(request: Request):
        """Re-evaluate advice right now."""
        c = conn()
        try:
            recommender.run_once(house, c, forecast_cache)
        finally:
            c.close()
        return _after_action(request)

    def _after_action(request: Request):
        if request.headers.get("HX-Request"):
            return dashboard_partial(request)
        return RedirectResponse("/", status_code=303)

    @app.get("/api/history")
    def history(hours: int = 24):
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)) \
            .isoformat(timespec="seconds")
        c = conn()
        try:
            series = {}
            for n in house.nodes:
                label = ("Outdoor" if n.location == OUTDOOR
                         else house.room(n.location).name)
                rows = db.readings_since(c, n.id, since)
                series[label] = [
                    {"ts": r["ts"], "temp_c": r["temp_c"], "rh": r["rh"]}
                    for r in rows if r["temp_c"] is not None
                ]
            return series
        finally:
            c.close()

    return app


def build_default_app() -> FastAPI:
    """Entry point for `uvicorn breeze.web.app:app` — configured via env vars."""
    return create_app(
        db_path=os.environ.get("BREEZE_DB", "data/breeze.db"),
        config_path=os.environ.get("BREEZE_CONFIG", "config/house.yaml"),
        forecast_cache=os.environ.get("BREEZE_FORECAST_CACHE", "data/forecast_cache.json"),
    )
