# secrets.example.py - copy to secrets.py, fill in your values, and upload to the ESP32.
# Keep this file out of your public GitHub repo (add it to .gitignore).

WIFI_SSID = "your-wifi-name"
WIFI_PASSWORD = "your-wifi-password"

# Any long random string. The web page must use the SAME value.
# It becomes part of the MQTT topic, so make it hard to guess,
# e.g. "fern-7Kq2xP9vLm4w"
DEVICE_ID = "change-me-7Kq2xP9vLm4w"

# Free public broker. The ESP32 uses plain MQTT (1883);
# the web page reaches the same broker over secure WebSockets.
MQTT_BROKER = "broker.hivemq.com"
MQTT_PORT = 1883
