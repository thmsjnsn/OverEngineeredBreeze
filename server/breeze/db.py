"""SQLite storage. One writer per process; WAL mode so ingest, recommender
and web can each hold their own connection to the same file."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    id        TEXT PRIMARY KEY,
    location  TEXT,                -- room id or 'outdoor'
    sensor    TEXT,
    status    TEXT DEFAULT 'unknown',  -- online | offline | unknown
    last_seen TEXT,                -- UTC ISO8601
    rssi      INTEGER
);

CREATE TABLE IF NOT EXISTS readings (
    id           INTEGER PRIMARY KEY,
    node_id      TEXT NOT NULL,
    ts           TEXT NOT NULL,    -- UTC ISO8601, server receipt time
    temp_c       REAL,
    rh           REAL,
    pressure_hpa REAL,
    gas_ohm      REAL,             -- BME688 raw gas resistance (NULL otherwise)
    iaq          REAL              -- reserved for BSEC-derived index
);
CREATE INDEX IF NOT EXISTS idx_readings_node_ts ON readings (node_id, ts);

CREATE TABLE IF NOT EXISTS window_states (
    id         INTEGER PRIMARY KEY,
    window_id  TEXT NOT NULL,
    state      TEXT NOT NULL CHECK (state IN ('open', 'closed')),
    source     TEXT NOT NULL,      -- user | assumed | sensor
    confidence REAL NOT NULL DEFAULT 1.0,
    ts         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_window_states_win_ts ON window_states (window_id, ts);

CREATE TABLE IF NOT EXISTS recommendations (
    id      INTEGER PRIMARY KEY,
    ts      TEXT NOT NULL,
    actions TEXT NOT NULL,         -- JSON: [{"window_id": ..., "action": "open"|"close"}]
    reasons TEXT NOT NULL,         -- JSON: ["human readable reason", ...]
    status  TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'confirmed', 'dismissed', 'superseded'))
);
"""


@dataclass
class Reading:
    node_id: str
    ts: str  # UTC ISO8601
    temp_c: Optional[float] = None
    rh: Optional[float] = None
    pressure_hpa: Optional[float] = None
    gas_ohm: Optional[float] = None
    iaq: Optional[float] = None


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: str | Path) -> sqlite3.Connection:
    """Open (and initialise) the database."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.executescript(SCHEMA)
    return conn


# --- nodes ------------------------------------------------------------------

def upsert_node(conn: sqlite3.Connection, node_id: str,
                location: Optional[str] = None, sensor: Optional[str] = None) -> None:
    conn.execute(
        """INSERT INTO nodes (id, location, sensor) VALUES (?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
             location = COALESCE(excluded.location, location),
             sensor   = COALESCE(excluded.sensor, sensor)""",
        (node_id, location, sensor),
    )
    conn.commit()


def set_node_status(conn: sqlite3.Connection, node_id: str, status: str) -> None:
    upsert_node(conn, node_id)
    conn.execute(
        "UPDATE nodes SET status = ?, last_seen = ? WHERE id = ?",
        (status, utcnow_iso(), node_id),
    )
    conn.commit()


def touch_node(conn: sqlite3.Connection, node_id: str, rssi: Optional[int] = None) -> None:
    conn.execute(
        "UPDATE nodes SET status = 'online', last_seen = ?, rssi = COALESCE(?, rssi) WHERE id = ?",
        (utcnow_iso(), rssi, node_id),
    )


# --- readings ---------------------------------------------------------------

def insert_reading(conn: sqlite3.Connection, r: Reading) -> None:
    conn.execute(
        """INSERT INTO readings (node_id, ts, temp_c, rh, pressure_hpa, gas_ohm, iaq)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (r.node_id, r.ts, r.temp_c, r.rh, r.pressure_hpa, r.gas_ohm, r.iaq),
    )
    conn.commit()


def latest_readings(conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    """Most recent reading per node."""
    rows = conn.execute(
        """SELECT r.* FROM readings r
           JOIN (SELECT node_id, MAX(ts) AS ts FROM readings GROUP BY node_id) m
             ON r.node_id = m.node_id AND r.ts = m.ts"""
    ).fetchall()
    return {row["node_id"]: row for row in rows}


def readings_since(conn: sqlite3.Connection, node_id: str, since_iso: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM readings WHERE node_id = ? AND ts >= ? ORDER BY ts",
        (node_id, since_iso),
    ).fetchall()


# --- window states ----------------------------------------------------------

def record_window_state(conn: sqlite3.Connection, window_id: str, state: str,
                        source: str = "user", confidence: float = 1.0) -> None:
    conn.execute(
        "INSERT INTO window_states (window_id, state, source, confidence, ts) VALUES (?, ?, ?, ?, ?)",
        (window_id, state, source, confidence, utcnow_iso()),
    )
    conn.commit()


def current_window_states(conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    """Latest recorded state per window."""
    rows = conn.execute(
        """SELECT w.* FROM window_states w
           JOIN (SELECT window_id, MAX(ts) AS ts FROM window_states GROUP BY window_id) m
             ON w.window_id = m.window_id AND w.ts = m.ts"""
    ).fetchall()
    return {row["window_id"]: row for row in rows}
