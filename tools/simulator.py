"""Fake sensor nodes for development without hardware.

Reads config/house.yaml and simulates every configured node with a plausible
diurnal cycle: outdoor temperature follows a sinusoid (coolest ~05:00, warmest
~15:00); each indoor room lags outdoor with first-order thermal inertia plus an
internal heat offset. BME688 nodes emit gas resistance with occasional "smog
events" (resistance dips) so the future air-quality gate can be exercised.

    python tools/simulator.py --config config/house.yaml --speedup 60

--speedup 60 → one real second = one simulated minute. Publish interval is in
real seconds; each message carries simulated conditions at the accelerated clock.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import paho.mqtt.client as mqtt

# allow running from repo root without installing the package
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from breeze.config import OUTDOOR, HouseConfig, load_house  # noqa: E402


def outdoor_temp(t: datetime, mean: float, amplitude: float) -> float:
    """Sinusoid with minimum ~05:00 and maximum ~15:00 local time."""
    hours = t.hour + t.minute / 60
    return mean + amplitude * math.sin((hours - 9) / 24 * 2 * math.pi)


class Simulator:
    def __init__(self, house: HouseConfig, mean: float, amplitude: float):
        self.house = house
        self.mean = mean
        self.amplitude = amplitude
        # per-room state: start at daily mean + typical indoor offset
        self.room_temp = {r.id: mean + 2.0 for r in house.rooms}
        self.smog_until: datetime | None = None

    def step(self, now: datetime, dt_minutes: float) -> dict[str, dict]:
        """Advance simulated indoor temperatures and build one payload per node."""
        t_out = outdoor_temp(now, self.mean, self.amplitude)

        # First-order lag toward outdoor + constant internal gains.
        # tau ~ 4h with windows closed (the simulator assumes closed windows —
        # window-state coupling arrives with the recommender milestone).
        tau_minutes = 240.0
        for room_id, t_in in self.room_temp.items():
            drift = (t_out - t_in) * (dt_minutes / tau_minutes)
            internal_gain = 0.4 * (dt_minutes / 60)  # people/appliances, °C per hour
            self.room_temp[room_id] = t_in + drift + internal_gain

        # occasional outdoor smog event lasting 1–3 simulated hours
        if self.smog_until and now > self.smog_until:
            self.smog_until = None
        if self.smog_until is None and random.random() < 0.002:
            self.smog_until = now + timedelta(hours=random.uniform(1, 3))

        payloads: dict[str, dict] = {}
        for node in self.house.nodes:
            if node.location == OUTDOOR:
                temp = t_out
                rh = min(95.0, 90 - 2.2 * (temp - 10))  # rough inverse coupling
            else:
                temp = self.room_temp[node.location]
                rh = 50.0
            payload = {
                "temp_c": round(temp + random.gauss(0, 0.08), 2),
                "rh": round(max(15.0, min(99.0, rh + random.gauss(0, 1.5))), 1),
                "pressure_hpa": round(1013 + 3 * math.sin(now.timestamp() / 86400) + random.gauss(0, 0.1), 1),
                "rssi": random.randint(-75, -50),
            }
            if node.sensor == "bme688":
                base = 12_000 if self.smog_until else 50_000  # smog → resistance dip
                payload["gas_ohm"] = round(base * random.uniform(0.9, 1.1))
            payloads[node.id] = payload
        return payloads


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default="config/house.yaml")
    ap.add_argument("--broker", default="localhost")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--interval", type=float, default=2.0, help="real seconds between publishes")
    ap.add_argument("--speedup", type=float, default=60.0, help="simulated seconds per real second")
    ap.add_argument("--mean", type=float, default=22.0, help="daily mean outdoor temp °C")
    ap.add_argument("--amplitude", type=float, default=7.0, help="daily temp swing ± °C")
    args = ap.parse_args()

    house = load_house(args.config)
    sim = Simulator(house, args.mean, args.amplitude)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="breeze-simulator")
    client.connect(args.broker, args.port, keepalive=30)
    client.loop_start()

    for node in house.nodes:
        client.publish(f"breeze/{node.id}/status", "online", retain=True)

    sim_now = datetime.now()
    dt_minutes = args.interval * args.speedup / 60
    print(f"simulating {len(house.nodes)} nodes -> {args.broker}:{args.port} "
          f"(1 real s = {args.speedup:g} sim s); Ctrl+C to stop")
    try:
        while True:
            payloads = sim.step(sim_now, dt_minutes)
            for node_id, payload in payloads.items():
                client.publish(f"breeze/{node_id}/reading", json.dumps(payload))
            print(f"[sim {sim_now:%d %H:%M}] " +
                  "  ".join(f"{nid}={p['temp_c']:.1f}°C" for nid, p in payloads.items()))
            sim_now += timedelta(minutes=dt_minutes)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    finally:
        for node in house.nodes:
            client.publish(f"breeze/{node.id}/status", "offline", retain=True)
        client.loop_stop()


if __name__ == "__main__":
    main()
