# AHT25 Monitor — USB / Wi-Fi

Python 3.11+ desktop monitor for ESP32 + 8 AHT25 sensors through TCA9548A.

## Install

```cmd
py -m pip install -r requirements.txt
py main.py
```

## Connection

Choose **USB** or **Wi-Fi** in the top connection bar.

### USB

- Select the COM port.
- Keep baud rate at 115200 unless the firmware is configured differently.
- Calibration commands are available over USB.

### Wi-Fi

1. On the ESP32, long-press the middle button to open the device menu.
2. Use the up/down buttons to select `WiFi CFG` and short-press the middle button.
3. Connect a phone or PC to the temporary access point `ESP32-CFG` (password `12345678`).
4. Open `http://192.168.4.1`, enter the router SSID and password, and press **Send**.
5. The credentials are stored in ESP32 NVS. The setup AP turns off and the ESP32 attempts to join the router.
6. When connected, the device IP is shown in the top-right corner of its display.
7. In the desktop app select **Wi-Fi**, enter that IP and press **Подключиться**.

The ESP32 exposes a read-only JSON endpoint at `http://<device-ip>/data`. The desktop app requests it through HTTP and feeds the same graph, table, aggregation and CSV pipeline as USB. The IP and selected transport are remembered by the desktop app.

If the router connection fails, the ESP32 times out after about 15 seconds and returns to normal measurement operation. Stored credentials remain available for the next boot; use `WiFi CFG` again to replace them.

**Limitations:** Wi-Fi is currently for telemetry only. Calibration and other serial commands remain USB-only. USB and Wi-Fi can coexist, but the desktop app should use one transport at a time.
