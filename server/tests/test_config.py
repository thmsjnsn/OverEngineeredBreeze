import pytest
from pydantic import ValidationError

from breeze.config import HouseConfig, load_house

VALID = {
    "site": {"latitude": 52.37, "longitude": 4.90},
    "rooms": [{"id": "living", "name": "Living room", "floor": 0}],
    "windows": [{"id": "w1", "room": "living", "orientation": "S"}],
    "nodes": [
        {"id": "n1", "location": "living", "sensor": "aht20_bmp280"},
        {"id": "n2", "location": "outdoor", "sensor": "bme688"},
    ],
}


def test_valid_config():
    cfg = HouseConfig.model_validate(VALID)
    assert cfg.windows[0].height == "low"  # default
    assert [n.id for n in cfg.outdoor_nodes] == ["n2"]


def test_window_unknown_room_rejected():
    bad = {**VALID, "windows": [{"id": "w1", "room": "attic", "orientation": "S"}]}
    with pytest.raises(ValidationError, match="unknown room"):
        HouseConfig.model_validate(bad)


def test_node_unknown_location_rejected():
    bad = {**VALID, "nodes": [{"id": "n1", "location": "garage"}]}
    with pytest.raises(ValidationError, match="unknown location"):
        HouseConfig.model_validate(bad)


def test_bad_orientation_rejected():
    bad = {**VALID, "windows": [{"id": "w1", "room": "living", "orientation": "UP"}]}
    with pytest.raises(ValidationError):
        HouseConfig.model_validate(bad)


def test_example_house_yaml_loads():
    # repo's example config must always validate
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / "config" / "house.example.yaml"
    cfg = load_house(path)
    assert cfg.rooms and cfg.windows and cfg.nodes
    assert cfg.outdoor_nodes, "example config should include an outdoor node"
