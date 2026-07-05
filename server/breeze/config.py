"""House configuration: rooms, windows, sensor nodes.

Loaded from ``config/house.yaml`` and validated with pydantic so that a typo
in a room id fails at startup, not silently at recommendation time.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, Field, model_validator

Orientation = Literal["N", "NE", "E", "SE", "S", "SW", "W", "NW"]

#: Special node location meaning "this node is outside the house".
OUTDOOR = "outdoor"


class Site(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    timezone: str = "auto"  # Open-Meteo accepts "auto"


class Room(BaseModel):
    id: str
    name: str
    floor: int = 0  # 0 = ground floor


class Window(BaseModel):
    id: str
    room: str
    orientation: Orientation
    height: Literal["low", "high"] = "low"  # relative height, for stack effect
    size: Literal["small", "medium", "large"] = "medium"
    name: Optional[str] = None  # display name; defaults to id


class Node(BaseModel):
    id: str
    location: str  # a room id, or OUTDOOR
    sensor: Literal["aht20_bmp280", "bme688"] = "aht20_bmp280"


class Comfort(BaseModel):
    """Tunable thresholds; defaults are sensible for a temperate climate."""
    target_c: float = 24.0        # only advise cooling when a room is above this
    hot_day_c: float = 28.0       # forecast max that triggers night pre-cooling
    min_gain_kj_kg: float = 3.0   # min enthalpy advantage before advising "open"
                                  # (≈ 3 °C dry-air equivalent — below this, not worth the walk)


class HouseConfig(BaseModel):
    site: Site
    rooms: list[Room]
    windows: list[Window]
    nodes: list[Node]
    comfort: Comfort = Comfort()

    @model_validator(mode="after")
    def _check_references(self) -> "HouseConfig":
        room_ids = {r.id for r in self.rooms}
        if len(room_ids) != len(self.rooms):
            raise ValueError("duplicate room ids")
        for w in self.windows:
            if w.room not in room_ids:
                raise ValueError(f"window {w.id!r} references unknown room {w.room!r}")
        for n in self.nodes:
            if n.location != OUTDOOR and n.location not in room_ids:
                raise ValueError(
                    f"node {n.id!r} references unknown location {n.location!r} "
                    f"(use a room id or {OUTDOOR!r})"
                )
        return self

    def room(self, room_id: str) -> Room:
        return next(r for r in self.rooms if r.id == room_id)

    @property
    def outdoor_nodes(self) -> list[Node]:
        return [n for n in self.nodes if n.location == OUTDOOR]


def load_house(path: str | Path) -> HouseConfig:
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return HouseConfig.model_validate(raw)
