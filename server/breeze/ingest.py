"""MQTT → SQLite ingest service.

Topics:
    breeze/<node_id>/reading   JSON payload from a sensor node
    breeze/<node_id>/status    "online" / "offline" (retained; offline is the LWT)

Payload example (fields beyond ``node`` are all optional; unknown fields ignored):
    {"temp_c": 21.4, "rh": 55.2, "pressure_hpa": 1012.8, "gas_ohm": 51234, "rssi": -61}

Readings are timestamped on receipt — nodes carry no clock.

Run:  python -m breeze.ingest --db ../data/breeze.db --config ../config/house.yaml
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
from typing import Optional

import paho.mqtt.client as mqtt

from . import db
from .config import HouseConfig, load_house

log = logging.getLogger("breeze.ingest")

TOPIC_READING = "breeze/+/reading"
TOPIC_STATUS = "breeze/+/status"

# Plausibility bounds — readings outside these are sensor glitches, not weather.
BOUNDS = {
    "temp_c": (-40.0, 60.0),
    "rh": (0.0, 100.0),
    "pressure_hpa": (800.0, 1100.0),
    "gas_ohm": (0.0, 10_000_000.0),
}


class PayloadError(ValueError):
    pass


def parse_reading(node_id: str, payload: bytes) -> tuple[db.Reading, Optional[int]]:
    """Validate a raw MQTT payload. Returns (reading, rssi). Pure — unit-testable."""
    try:
        data = json.loads(payload)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise PayloadError(f"invalid JSON: {e}") from e
    if not isinstance(data, dict):
        raise PayloadError("payload is not a JSON object")

    fields: dict[str, Optional[float]] = {}
    for key, (lo, hi) in BOUNDS.items():
        value = data.get(key)
        if value is None:
            fields[key] = None
            continue
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise PayloadError(f"{key} is not a number: {value!r}")
        if not lo <= value <= hi:
            raise PayloadError(f"{key}={value} outside plausible range [{lo}, {hi}]")
        fields[key] = float(value)

    if all(v is None for v in fields.values()):
        raise PayloadError("payload contains no known sensor fields")

    rssi = data.get("rssi")
    if rssi is not None and not isinstance(rssi, int):
        rssi = None

    return db.Reading(node_id=node_id, ts=db.utcnow_iso(), **fields), rssi


def node_id_from_topic(topic: str) -> Optional[str]:
    parts = topic.split("/")
    if len(parts) == 3 and parts[0] == "breeze" and parts[1]:
        return parts[1]
    return None


class IngestService:
    def __init__(self, conn: sqlite3.Connection, house: Optional[HouseConfig] = None):
        self.conn = conn
        if house:  # pre-register configured nodes so the dashboard can show them
            for n in house.nodes:
                db.upsert_node(conn, n.id, location=n.location, sensor=n.sensor)

    # paho callback API v2 signatures
    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.error("MQTT connect failed: %s", reason_code)
            return
        client.subscribe([(TOPIC_READING, 0), (TOPIC_STATUS, 0)])
        log.info("connected, subscribed to %s and %s", TOPIC_READING, TOPIC_STATUS)

    def on_message(self, client, userdata, msg):
        node_id = node_id_from_topic(msg.topic)
        if node_id is None:
            return
        try:
            if msg.topic.endswith("/status"):
                status = msg.payload.decode("utf-8", "replace").strip()
                if status in ("online", "offline"):
                    db.set_node_status(self.conn, node_id, status)
                    log.info("node %s -> %s", node_id, status)
            else:
                reading, rssi = parse_reading(node_id, msg.payload)
                db.upsert_node(self.conn, node_id)
                db.insert_reading(self.conn, reading)
                db.touch_node(self.conn, node_id, rssi)
                self.conn.commit()
                log.debug("reading from %s: %s", node_id, reading)
        except PayloadError as e:
            log.warning("bad payload from %s: %s", node_id, e)
        except sqlite3.Error:
            log.exception("database error handling message from %s", node_id)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--broker", default="localhost")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--db", default="data/breeze.db")
    ap.add_argument("--config", default=None, help="path to house.yaml (optional)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    house = load_house(args.config) if args.config else None
    conn = db.connect(args.db)
    service = IngestService(conn, house)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="breeze-ingest")
    client.on_connect = service.on_connect
    client.on_message = service.on_message
    client.reconnect_delay_set(min_delay=1, max_delay=60)
    client.connect(args.broker, args.port, keepalive=30)
    log.info("ingest running against %s:%s, db=%s", args.broker, args.port, args.db)
    client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    main()
