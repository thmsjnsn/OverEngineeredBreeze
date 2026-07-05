# OverEngineeredBreeze

Passive cooling advisor: ESP32 sensor nodes (temp/humidity/pressure, plus BME688
air quality outdoors) report over MQTT to a Raspberry Pi, which tells you which
doors and windows to open — and when — to cool the house with outside air.
Physics-based rules first (enthalpy comparison, night pre-cooling, cross-
ventilation by wind direction); a per-room learned thermal model refines the
advice once enough confirmed data accumulates.

## Layout

| Path | What |
|---|---|
| `server/breeze/` | Python package: ingest, storage, recommender, web UI |
| `tools/simulator.py` | Fake sensor nodes — full dev loop without hardware |
| `config/house.yaml` | Your rooms, windows (orientation/height), node placement |
| `firmware/` | ESP32 PlatformIO project (AHT20+BMP280 and BME688 variants) |
| `deploy/` | Mosquitto config, systemd units, Pi setup guide |

## Dev quickstart (any machine, no hardware needed)

Requires [uv](https://docs.astral.sh/uv/) and an MQTT broker
([Mosquitto](https://mosquitto.org/download/)) on localhost.

```sh
cp config/house.example.yaml config/house.yaml   # then edit: your rooms, windows,
                                                 # coordinates (house.yaml stays local/untracked)
cd server
uv sync            # creates .venv with Python 3.12 + deps
uv run pytest      # unit tests

# terminal 1 — ingest service
uv run python -m breeze.ingest --db ../data/breeze.db --config ../config/house.yaml

# terminal 2 — simulated sensor nodes (1 real s = 1 sim min)
uv run python ../tools/simulator.py --config ../config/house.yaml
```

Readings accumulate in `data/breeze.db` (SQLite, WAL mode).

## MQTT contract

- `breeze/<node_id>/reading` — JSON:
  `{"temp_c": 21.4, "rh": 55.2, "pressure_hpa": 1012.8, "gas_ohm": 51234, "rssi": -61}`
  (all fields optional; server timestamps on receipt)
- `breeze/<node_id>/status` — retained `online`/`offline`; `offline` is the node's LWT.

## Roadmap

M1 data core ✅ → M2 ESP32 firmware → M3 weather + physics recommender →
M4 web dashboard → M5 learned thermal model → M6 Pi deployment.
