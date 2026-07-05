// Copy this file to secrets.h (gitignored) and fill in per node.
#pragma once

#define WIFI_SSID "your-wifi-name"
#define WIFI_PASS "your-wifi-password"

#define MQTT_HOST "192.168.1.50"   // Raspberry Pi IP
#define MQTT_PORT 1883

// Must match a node id in config/house.yaml (topic becomes breeze/<NODE_ID>/reading)
#define NODE_ID "esp32-living"

#define PUBLISH_INTERVAL_MS 60000UL
