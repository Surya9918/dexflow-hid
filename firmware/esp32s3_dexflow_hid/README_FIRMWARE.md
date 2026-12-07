# ESP32-S3 Composite BLE HID Bridge Firmware Guide

## 1. Compatible Hardware Models

- **Recommended**: [Espressif ESP32-S3-DevKitC-1](https://www.espressif.com/sites/default/files/documentation/esp32-s3_datasheet_en.pdf) (`ESP32-S3-WROOM-1`, ~$8–$10 USD) or **Seeed Studio XIAO ESP32S3** (~$7.50 USD).
- **Why ESP32-S3?**: Features Bluetooth LE 5.0 (`ESP-IDF esp_hidd` / `BLEHIDDevice`) and high-speed USB Serial/JTAG + USB-OTG controller ([ESP32-S3 USB-OTG User Guide](https://docs.espressif.com/projects/esp-dev-kits/en/latest/esp32s3/esp32-s3-usb-otg/user_guide.html)).

## 2. Flashing Instructions (PlatformIO or Arduino IDE)

### Option A — PlatformIO CLI (Reproducible Build)
```powershell
cd firmware/esp32s3_dexflow_hid
pio run --target upload
```

### Option B — Arduino IDE (2.x on Windows 11 ARM64/x64)
1. Install board package **esp32 by Espressif Systems** (`v2.0.17+` or `v3.0+`).
2. Select Board: **ESP32S3 Dev Module** (or **XIAO_ESP32S3**).
3. Set **USB CDC On Boot: "Disabled"** (if using UART USB port) or **"Enabled"** (if using native USB port).
4. Open `firmware/esp32s3_dexflow_hid/esp32s3_dexflow_hid.ino` and click **Upload**.

## 3. Pairing with Samsung Galaxy S23 FE (Samsung DeX)

1. Plug the flashed ESP32-S3 into your Surface Laptop 7 via USB-C.
2. On your **Samsung Galaxy S23 FE**, open **Settings -> Connections -> Bluetooth**.
3. Scan for available devices and tap **`DeXFlow HID Bridge`**.
4. Confirm the Bluetooth pairing prompt on the phone. Android will register `DeXFlow HID Bridge` as a physical **Keyboard and Mouse** input device.
5. Launch **Samsung DeX** on your Galaxy S23 FE; moving the mouse across your configured laptop screen edge will immediately move the native DeX cursor.
