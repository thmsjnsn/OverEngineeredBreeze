# Breeze node firmware (ESP32-C3 SuperMini)

## Wiring (I2C, both sensor variants)

| Sensor pin | ESP32-C3 SuperMini |
|---|---|
| VIN / VCC | 3V3 |
| GND | GND |
| SDA | GPIO 8 |
| SCL | GPIO 9 |

Different pins? Change `I2C_SDA_PIN` / `I2C_SCL_PIN` in `platformio.ini`.

## Flashing a node

1. `cp src/secrets.example.h src/secrets.h` and edit: Wi-Fi credentials,
   the Pi's IP, and the **node id** (must match an entry in `config/house.yaml`).
2. Plug the board in via USB and run:

   ```sh
   pio run -e aht20_bmp280 -t upload      # AHT20+BMP280 combo boards
   pio run -e bme688 -t upload            # BME688 boards (outdoor / air quality)
   pio device monitor                     # watch it join Wi-Fi and publish
   ```

   If the upload doesn't start: hold BOOT, tap RESET, release BOOT, retry.

3. Repeat per node — only `NODE_ID` (and possibly the env) changes.

## Behaviour

- Publishes JSON to `breeze/<NODE_ID>/reading` every 60 s
  (`temp_c`, `rh`, `pressure_hpa`, `rssi`, plus `gas_ohm` on BME688).
- `breeze/<NODE_ID>/status` is `online`/`offline` (retained, LWT-backed) —
  the dashboard's node table reads this.
- No clock on the node; the server timestamps on receipt.
- Auto-reconnects Wi-Fi/MQTT; reboots itself after 5 min fully offline.
- BMP280/BME688 I2C address is auto-probed (0x76/0x77 modules both work).
