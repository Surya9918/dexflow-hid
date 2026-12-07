/*
 * DeXFlow HID — ESP32-S3 Bluetooth LE 5.0 Composite Mouse & Keyboard Firmware
 * Target: Espressif ESP32-S3 (ESP32-S3-DevKitC-1 / Seeed XIAO ESP32S3)
 * Client: Samsung Galaxy S23 FE running Samsung DeX (Android 13+ / One UI 5.1+)
 * Host Link: USB Serial (921,600 baud, binary framed protocol v1 with CRC-16/CCITT-FALSE)
 */

#include <Arduino.h>
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>
#include <BLEHIDDevice.h>
#include "hid_descriptors.h"
#include "protocol.h"
#include "serial_parser.h"

static BLEHIDDevice* g_hid = nullptr;
static BLECharacteristic* g_kbdInput = nullptr;
static BLECharacteristic* g_mouseInput = nullptr;
static volatile bool g_bleConnected = false;
static uint32_t g_lastHostActivityMs = 0;
static bool g_anyInputActive = false;
static DxSerialParser g_serialParser;

// Watchdog timeout: if host serial stops sending while keys/buttons are held, auto-release after 1500 ms
static const uint32_t HOST_WATCHDOG_TIMEOUT_MS = 1500;

static void releaseAllHidInputs() {
    if (!g_bleConnected) {
        g_anyInputActive = false;
        return;
    }
    uint8_t kbdZero[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    uint8_t mouseZero[7] = {0, 0, 0, 0, 0, 0, 0};
    if (g_kbdInput != nullptr) {
        g_kbdInput->setValue(kbdZero, sizeof(kbdZero));
        g_kbdInput->notify();
    }
    if (g_mouseInput != nullptr) {
        g_mouseInput->setValue(mouseZero, sizeof(mouseZero));
        g_mouseInput->notify();
    }
    g_anyInputActive = false;
}

static void sendSerialFrame(uint8_t msgType, uint8_t seq, const uint8_t* payload, uint8_t payloadLen) {
    uint8_t buf[6 + DX_MAX_PAYLOAD + 2];
    if (payloadLen > DX_MAX_PAYLOAD) {
        payloadLen = DX_MAX_PAYLOAD;
    }
    buf[0] = DX_MAGIC_1;
    buf[1] = DX_MAGIC_2;
    buf[2] = DX_VERSION;
    buf[3] = msgType;
    buf[4] = seq;
    buf[5] = payloadLen;
    for (uint8_t i = 0; i < payloadLen; ++i) {
        buf[6 + i] = payload[i];
    }
    uint16_t crc = dx_crc16_ccitt(buf, 6 + payloadLen);
    buf[6 + payloadLen] = (uint8_t)((crc >> 8) & 0xFF);
    buf[6 + payloadLen + 1] = (uint8_t)(crc & 0xFF);
    Serial.write(buf, 6 + payloadLen + 2);
}

class DeXFlowBleServerCallbacks : public BLEServerCallbacks {
    void onConnect(BLEServer* pServer) override {
        g_bleConnected = true;
        uint8_t state = 0x01;
        sendSerialFrame(EVT_BLE_STATE, 0, &state, 1);
    }

    void onDisconnect(BLEServer* pServer) override {
        g_bleConnected = false;
        g_anyInputActive = false;
        uint8_t state = 0x00;
        sendSerialFrame(EVT_BLE_STATE, 0, &state, 1);
        pServer->getAdvertising()->start();
    }
};

static void setupBleCompositeHid() {
    BLEDevice::init("DeXFlow HID Bridge");
    BLEServer* pServer = BLEDevice::createServer();
    pServer->setCallbacks(new DeXFlowBleServerCallbacks());

    g_hid = new BLEHIDDevice(pServer);
    g_kbdInput = g_hid->inputReport(1);   // Report ID 1: 8-byte Keyboard
    g_mouseInput = g_hid->inputReport(2); // Report ID 2: 7-byte Relative Mouse

    g_hid->manufacturer()->setValue("DeXFlow Systems");
    g_hid->pnp(0x02, 0x303A, 0x8201, 0x0100);
    g_hid->hidInfo(0x00, 0x01);

    BLESecurity* pSecurity = new BLESecurity();
    pSecurity->setAuthenticationMode(ESP_LE_AUTH_BOND);

    g_hid->reportMap((uint8_t*)DEXFLOW_COMPOSITE_REPORT_MAP, sizeof(DEXFLOW_COMPOSITE_REPORT_MAP));
    g_hid->startServices();
    g_hid->setBatteryLevel(100);

    BLEAdvertising* pAdvertising = pServer->getAdvertising();
    pAdvertising->setAppearance(HID_KEYBOARD);
    pAdvertising->addServiceUUID(g_hid->hidService()->getUUID());
    pAdvertising->setScanResponse(true);
    pAdvertising->start();
}

static void onParsedFrame(uint8_t msgType, uint8_t seq, const uint8_t* payload, uint8_t len, void* /*ctx*/) {
    g_lastHostActivityMs = millis();

    switch (msgType) {
        case CMD_PING: {
            uint8_t status = g_bleConnected ? 0x01 : 0x00;
            sendSerialFrame(RSP_ACK, seq, &status, 1);
            break;
        }
        case CMD_GET_STATUS: {
            uint8_t status = g_bleConnected ? 0x01 : 0x00;
            sendSerialFrame(RSP_STATUS, seq, &status, 1);
            break;
        }
        case CMD_KEYBOARD_REPORT: {
            if (len == 8 && g_bleConnected && g_kbdInput != nullptr) {
                g_kbdInput->setValue((uint8_t*)payload, 8);
                g_kbdInput->notify();
                bool anyPressed = false;
                for (uint8_t i = 0; i < 8; ++i) {
                    if (payload[i] != 0) anyPressed = true;
                }
                g_anyInputActive = anyPressed;
            }
            break;
        }
        case CMD_MOUSE_REPORT: {
            if (len == 7 && g_bleConnected && g_mouseInput != nullptr) {
                g_mouseInput->setValue((uint8_t*)payload, 7);
                g_mouseInput->notify();
                if (payload[0] != 0) {
                    g_anyInputActive = true;
                }
            }
            break;
        }
        case CMD_RELEASE_ALL: {
            releaseAllHidInputs();
            break;
        }
        case CMD_RESET_BLE: {
            releaseAllHidInputs();
            BLEDevice::getServer()->getAdvertising()->start();
            uint8_t status = g_bleConnected ? 0x01 : 0x00;
            sendSerialFrame(RSP_ACK, seq, &status, 1);
            break;
        }
        default: {
            uint8_t err = 0xFF;
            sendSerialFrame(RSP_NACK, seq, &err, 1);
            break;
        }
    }
}

static void onParserNack(uint8_t seq, uint8_t errCode, void* /*ctx*/) {
    sendSerialFrame(RSP_NACK, seq, &errCode, 1);
}

static void pollSerialInput() {
    while (Serial.available() > 0) {
        uint8_t b = (uint8_t)Serial.read();
        dx_parser_feed_byte(&g_serialParser, b, onParsedFrame, onParserNack, nullptr);
    }
}

void setup() {
    dx_parser_init(&g_serialParser);
    Serial.begin(921600);
    setupBleCompositeHid();
    g_lastHostActivityMs = millis();
}

void loop() {
    pollSerialInput();
    if (g_anyInputActive && (millis() - g_lastHostActivityMs) > HOST_WATCHDOG_TIMEOUT_MS) {
        releaseAllHidInputs();
    }
}
