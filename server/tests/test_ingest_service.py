"""Drive IngestService.on_message with stub MQTT messages — verifies the
message → validation → SQLite path without needing a live broker."""

import json
from types import SimpleNamespace

from breeze import db
from breeze.config import HouseConfig
from breeze.ingest import IngestService

HOUSE = HouseConfig.model_validate({
    "site": {"latitude": 52.37, "longitude": 4.90},
    "rooms": [{"id": "living", "name": "Living room"}],
    "windows": [{"id": "w1", "room": "living", "orientation": "S"}],
    "nodes": [{"id": "esp32-living", "location": "living", "sensor": "aht20_bmp280"}],
})


def msg(topic: str, payload) -> SimpleNamespace:
    if isinstance(payload, dict):
        payload = json.dumps(payload).encode()
    elif isinstance(payload, str):
        payload = payload.encode()
    return SimpleNamespace(topic=topic, payload=payload)


def make_service(tmp_path):
    conn = db.connect(tmp_path / "test.db")
    return IngestService(conn, HOUSE), conn


def test_configured_nodes_preregistered(tmp_path):
    _, conn = make_service(tmp_path)
    row = conn.execute("SELECT * FROM nodes WHERE id='esp32-living'").fetchone()
    assert row["location"] == "living"


def test_reading_message_stored_and_node_touched(tmp_path):
    service, conn = make_service(tmp_path)
    service.on_message(None, None, msg("breeze/esp32-living/reading",
                                       {"temp_c": 24.5, "rh": 48.0, "rssi": -58}))
    latest = db.latest_readings(conn)
    assert latest["esp32-living"]["temp_c"] == 24.5
    node = conn.execute("SELECT * FROM nodes WHERE id='esp32-living'").fetchone()
    assert node["status"] == "online"
    assert node["rssi"] == -58
    assert node["location"] == "living"  # metadata survived the bare upsert


def test_unconfigured_node_auto_registered(tmp_path):
    service, conn = make_service(tmp_path)
    service.on_message(None, None, msg("breeze/esp32-new/reading", {"temp_c": 20.0}))
    assert "esp32-new" in db.latest_readings(conn)


def test_status_message_updates_node(tmp_path):
    service, conn = make_service(tmp_path)
    service.on_message(None, None, msg("breeze/esp32-living/status", "offline"))
    node = conn.execute("SELECT * FROM nodes WHERE id='esp32-living'").fetchone()
    assert node["status"] == "offline"


def test_bad_payload_does_not_crash_or_store(tmp_path):
    service, conn = make_service(tmp_path)
    service.on_message(None, None, msg("breeze/esp32-living/reading", "garbage"))
    service.on_message(None, None, msg("breeze/esp32-living/reading", {"temp_c": 999}))
    assert db.latest_readings(conn) == {}
