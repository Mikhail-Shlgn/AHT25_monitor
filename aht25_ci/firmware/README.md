# ESP32 AHT25 firmware with Wi-Fi telemetry

## Libraries

Install/select an ESP32 Arduino core, plus the same libraries used by the existing firmware:
- Adafruit AHTX0
- LovyanGFX

`WiFi`, `WebServer` and `Preferences` are included with the ESP32 Arduino core. No separate library install is required for them.

## Wi-Fi setup on the device

1. Long-press the middle button to open the menu.
2. Use the up/down buttons to select `WiFi CFG`.
3. Short-press the middle button. The device starts AP `ESP32-CFG`, password `12345678`.
4. Connect a phone/PC to that AP and open `http://192.168.4.1`.
5. Enter the router SSID and password, then press `Send`.
6. Credentials are stored in ESP32 NVS. AP mode turns off automatically and the device tries to connect to the router.
7. The station IP is displayed in the top-right of the main screen. If connection fails within 15 seconds, Wi-Fi is switched off and normal measurement continues.

On subsequent boots the firmware automatically attempts to reconnect using stored credentials.

## Desktop endpoint

`GET http://<device-ip>/data` returns JSON with eight channel objects:

```json
{"channels":[{"ch":0,"valid":true,"t":23.1,"h":45.2}],"ip":"192.168.1.50"}
```

The example is abbreviated; the actual response includes CH0 through CH7. Invalid sensor values are represented by `valid:false`, `t:null`, `h:null`.

Wi-Fi is read-only telemetry. Calibration/control commands continue to use USB serial at 115200 baud.
