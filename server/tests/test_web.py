"""Dashboard routes via TestClient — rendering, confirm/dismiss flow,
manual window correction, history API."""

import json

import pytest
import yaml
from fastapi.testclient import TestClient

from breeze import db
from breeze.web.app import create_app

HOUSE_YAML = {
    "site": {"latitude": 52.37, "longitude": 4.90},
    "rooms": [{"id": "living", "name": "Living room", "floor": 0}],
    "windows": [{"id": "living_front", "room": "living", "orientation": "NW"}],
    "nodes": [
        {"id": "n-living", "location": "living"},
        {"id": "n-out", "location": "outdoor", "sensor": "bme688"},
    ],
}


@pytest.fixture
def client(tmp_path):
    cfg = tmp_path / "house.yaml"
    cfg.write_text(yaml.safe_dump(HOUSE_YAML), encoding="utf-8")
    db_path = tmp_path / "test.db"

    conn = db.connect(db_path)
    db.upsert_node(conn, "n-living", "living", "aht20_bmp280")
    db.upsert_node(conn, "n-out", "outdoor", "bme688")
    db.insert_reading(conn, db.Reading("n-living", db.utcnow_iso(),
                                       temp_c=26.4, rh=45.0))
    db.insert_reading(conn, db.Reading("n-out", db.utcnow_iso(),
                                       temp_c=19.0, rh=50.0, gas_ohm=50_000.0))
    conn.execute(
        "INSERT INTO recommendations (ts, actions, reasons) VALUES (?, ?, ?)",
        (db.utcnow_iso(),
         json.dumps([{"window_id": "living_front", "action": "open"}]),
         json.dumps(["Living room: cooler outside"])),
    )
    conn.commit()
    conn.close()

    app = create_app(str(db_path), str(cfg))
    with TestClient(app) as c:
        c.db_path = db_path
        yield c


def test_dashboard_renders(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "Living room" in r.text
    assert "26.4°C" in r.text
    assert "19.0°C" in r.text          # outdoor card
    assert "cooler outside" in r.text  # recommendation reason
    assert "OPEN" in r.text


def test_confirm_writes_window_state_and_status(client):
    r = client.post("/recommendations/1/confirm", headers={"HX-Request": "true"})
    assert r.status_code == 200
    conn = db.connect(client.db_path)
    states = db.current_window_states(conn)
    assert states["living_front"]["state"] == "open"
    assert states["living_front"]["source"] == "user"
    rec = conn.execute("SELECT status FROM recommendations WHERE id=1").fetchone()
    assert rec["status"] == "confirmed"


def test_dismiss_leaves_window_state_untouched(client):
    client.post("/recommendations/1/dismiss", headers={"HX-Request": "true"})
    conn = db.connect(client.db_path)
    assert db.current_window_states(conn) == {}
    rec = conn.execute("SELECT status FROM recommendations WHERE id=1").fetchone()
    assert rec["status"] == "dismissed"


def test_manual_window_correction(client):
    r = client.post("/windows/living_front/set/open", headers={"HX-Request": "true"})
    assert r.status_code == 200
    conn = db.connect(client.db_path)
    assert db.current_window_states(conn)["living_front"]["state"] == "open"


def test_manual_window_unknown_id_404(client):
    assert client.post("/windows/nope/set/open").status_code == 404


def test_history_api(client):
    data = client.get("/api/history?hours=24").json()
    assert "Living room" in data and "Outdoor" in data
    assert data["Living room"][0]["temp_c"] == 26.4


def test_confirm_missing_recommendation_404(client):
    assert client.post("/recommendations/999/confirm").status_code == 404
