from breeze import db


def make_conn(tmp_path):
    return db.connect(tmp_path / "test.db")


def test_reading_roundtrip(tmp_path):
    conn = make_conn(tmp_path)
    r = db.Reading(node_id="n1", ts="2026-07-05T12:00:00+00:00",
                   temp_c=21.5, rh=55.0, pressure_hpa=1013.2, gas_ohm=50000.0)
    db.insert_reading(conn, r)
    latest = db.latest_readings(conn)
    assert latest["n1"]["temp_c"] == 21.5
    assert latest["n1"]["gas_ohm"] == 50000.0


def test_latest_readings_picks_newest(tmp_path):
    conn = make_conn(tmp_path)
    db.insert_reading(conn, db.Reading("n1", "2026-07-05T12:00:00+00:00", temp_c=20.0))
    db.insert_reading(conn, db.Reading("n1", "2026-07-05T12:01:00+00:00", temp_c=21.0))
    assert db.latest_readings(conn)["n1"]["temp_c"] == 21.0


def test_node_upsert_preserves_fields(tmp_path):
    conn = make_conn(tmp_path)
    db.upsert_node(conn, "n1", location="living", sensor="aht20_bmp280")
    db.upsert_node(conn, "n1")  # bare upsert (e.g. from ingest) must not wipe metadata
    row = conn.execute("SELECT * FROM nodes WHERE id='n1'").fetchone()
    assert row["location"] == "living"
    assert row["sensor"] == "aht20_bmp280"


def test_node_status(tmp_path):
    conn = make_conn(tmp_path)
    db.set_node_status(conn, "n1", "online")
    row = conn.execute("SELECT * FROM nodes WHERE id='n1'").fetchone()
    assert row["status"] == "online"
    assert row["last_seen"] is not None


def test_window_state_latest_wins(tmp_path):
    conn = make_conn(tmp_path)
    db.record_window_state(conn, "w1", "open", source="user")
    db.record_window_state(conn, "w1", "closed", source="user")
    states = db.current_window_states(conn)
    assert states["w1"]["state"] == "closed"
