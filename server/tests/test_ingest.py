import json

import pytest

from breeze.ingest import PayloadError, node_id_from_topic, parse_reading


def payload(**kwargs) -> bytes:
    return json.dumps(kwargs).encode()


def test_valid_full_payload():
    r, rssi = parse_reading("n1", payload(temp_c=21.4, rh=55.2, pressure_hpa=1012.8,
                                          gas_ohm=51234, rssi=-61))
    assert r.node_id == "n1"
    assert r.temp_c == 21.4
    assert r.gas_ohm == 51234.0
    assert rssi == -61
    assert r.ts  # server-side timestamp assigned


def test_partial_payload_ok():
    r, rssi = parse_reading("n1", payload(temp_c=19.0))
    assert r.temp_c == 19.0
    assert r.rh is None and r.pressure_hpa is None
    assert rssi is None


@pytest.mark.parametrize("bad", [
    b"not json",
    b"[1,2,3]",
    payload(),                       # no known fields
    payload(rssi=-60),               # rssi alone is not a reading
    payload(temp_c=999),             # out of range
    payload(rh=-5),
    payload(pressure_hpa=200),
    payload(temp_c="warm"),          # wrong type
    payload(temp_c=True),            # bool is not a measurement
])
def test_bad_payloads_rejected(bad):
    with pytest.raises(PayloadError):
        parse_reading("n1", bad)


def test_unknown_fields_ignored():
    r, _ = parse_reading("n1", payload(temp_c=20.0, firmware="1.2.3", uptime_s=4242))
    assert r.temp_c == 20.0


def test_topic_parsing():
    assert node_id_from_topic("breeze/esp32-living/reading") == "esp32-living"
    assert node_id_from_topic("breeze/esp32-living/status") == "esp32-living"
    assert node_id_from_topic("other/esp32/reading") is None
    assert node_id_from_topic("breeze//reading") is None
