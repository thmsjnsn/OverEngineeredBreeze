// OverEngineeredBreeze sensor node — ESP32-C3 SuperMini
//
// Reads temp/RH/pressure (and gas resistance on BME688) and publishes JSON to
//   breeze/<NODE_ID>/reading        every PUBLISH_INTERVAL_MS
//   breeze/<NODE_ID>/status         "online"/"offline", retained; offline = MQTT LWT
//
// The server timestamps readings on receipt — this node keeps no clock.
// If Wi-Fi/MQTT stay down for 5 minutes the node reboots itself.

#include <Arduino.h>
#include <WiFi.h>
#include <Wire.h>
#include <PubSubClient.h>
#include "secrets.h"

#ifndef I2C_SDA_PIN
#define I2C_SDA_PIN 8
#endif
#ifndef I2C_SCL_PIN
#define I2C_SCL_PIN 9
#endif

// ---------------------------------------------------------------- sensors --
#if defined(SENSOR_BME688)
#include <Adafruit_BME680.h>
Adafruit_BME680 bme;

static bool sensorInit() {
  if (!bme.begin(0x76) && !bme.begin(0x77)) return false;
  bme.setTemperatureOversampling(BME680_OS_4X);
  bme.setHumidityOversampling(BME680_OS_2X);
  bme.setPressureOversampling(BME680_OS_4X);
  bme.setIIRFilterSize(BME680_FILTER_SIZE_3);
  bme.setGasHeater(320, 150);  // 320 °C for 150 ms — standard profile
  return true;
}

// returns false on read failure; gas_ohm < 0 means "not available this cycle"
static bool sensorRead(float &temp_c, float &rh, float &pressure_hpa, float &gas_ohm) {
  if (!bme.performReading()) return false;
  temp_c = bme.temperature;
  rh = bme.humidity;
  pressure_hpa = bme.pressure / 100.0f;
  gas_ohm = bme.gas_resistance > 0 ? (float)bme.gas_resistance : -1.0f;
  return true;
}

#elif defined(SENSOR_AHT20_BMP280)
#include <Adafruit_AHTX0.h>
#include <Adafruit_BMP280.h>
Adafruit_AHTX0 aht;
Adafruit_BMP280 bmp;

static bool sensorInit() {
  if (!aht.begin()) return false;                      // 0x38
  if (!bmp.begin(0x77) && !bmp.begin(0x76)) return false;
  bmp.setSampling(Adafruit_BMP280::MODE_NORMAL,
                  Adafruit_BMP280::SAMPLING_X2,        // temperature
                  Adafruit_BMP280::SAMPLING_X4,        // pressure
                  Adafruit_BMP280::FILTER_X4,
                  Adafruit_BMP280::STANDBY_MS_500);
  return true;
}

static bool sensorRead(float &temp_c, float &rh, float &pressure_hpa, float &gas_ohm) {
  sensors_event_t humidity, temp;
  if (!aht.getEvent(&humidity, &temp)) return false;
  temp_c = temp.temperature;                            // AHT20's thermometer
  rh = humidity.relative_humidity;
  pressure_hpa = bmp.readPressure() / 100.0f;
  gas_ohm = -1.0f;                                      // not equipped
  return true;
}

#else
#error "Define SENSOR_AHT20_BMP280 or SENSOR_BME688 (see platformio.ini envs)"
#endif

// ------------------------------------------------------------- networking --
WiFiClient net;
PubSubClient mqtt(net);

char topicReading[48];
char topicStatus[48];
unsigned long lastPublish = 0;
unsigned long lastConnected = 0;  // millis() when we last had broker contact

static void ensureWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.printf("wifi: connecting to %s...\n", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) delay(250);
  if (WiFi.status() == WL_CONNECTED)
    Serial.printf("wifi: connected, ip=%s rssi=%d\n",
                  WiFi.localIP().toString().c_str(), WiFi.RSSI());
}

static void ensureMqtt() {
  if (mqtt.connected()) return;
  // LWT: broker marks us offline (retained) if we vanish
  if (mqtt.connect(NODE_ID, topicStatus, 0, true, "offline")) {
    mqtt.publish(topicStatus, "online", true);
    Serial.println("mqtt: connected");
  }
}

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.printf("\nbreeze node %s starting\n", NODE_ID);

  snprintf(topicReading, sizeof(topicReading), "breeze/%s/reading", NODE_ID);
  snprintf(topicStatus, sizeof(topicStatus), "breeze/%s/status", NODE_ID);

  Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN);
  while (!sensorInit()) {
    Serial.println("sensor: init failed, retrying in 5s (check wiring/address)");
    delay(5000);
  }
  Serial.println("sensor: ok");

  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setKeepAlive(30);
  lastConnected = millis();
}

void loop() {
  ensureWifi();
  ensureMqtt();
  mqtt.loop();

  if (mqtt.connected()) {
    lastConnected = millis();
  } else if (millis() - lastConnected > 5UL * 60UL * 1000UL) {
    Serial.println("offline for 5 min — rebooting");
    ESP.restart();
  }

  if (mqtt.connected() &&
      (lastPublish == 0 || millis() - lastPublish >= PUBLISH_INTERVAL_MS)) {
    float temp_c, rh, pressure_hpa, gas_ohm;
    if (sensorRead(temp_c, rh, pressure_hpa, gas_ohm)) {
      char payload[192];
      int n = snprintf(payload, sizeof(payload),
                       "{\"temp_c\":%.2f,\"rh\":%.1f,\"pressure_hpa\":%.1f,\"rssi\":%d",
                       temp_c, rh, pressure_hpa, WiFi.RSSI());
      if (gas_ohm >= 0)
        n += snprintf(payload + n, sizeof(payload) - n, ",\"gas_ohm\":%.0f", gas_ohm);
      snprintf(payload + n, sizeof(payload) - n, "}");

      if (mqtt.publish(topicReading, payload)) {
        Serial.printf("pub: %s\n", payload);
        lastPublish = millis();
      }
    } else {
      Serial.println("sensor: read failed, skipping cycle");
      lastPublish = millis();  // don't hammer a failing sensor
    }
  }

  delay(50);
}
