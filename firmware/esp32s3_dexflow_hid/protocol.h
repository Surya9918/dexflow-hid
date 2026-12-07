#pragma once
#include <stdint.h>
#include <stddef.h>

#define DX_MAGIC_1 0x44
#define DX_MAGIC_2 0x58
#define DX_VERSION 0x01
#define DX_MAX_PAYLOAD 64

enum DxFrameType : uint8_t {
    CMD_PING            = 0x01,
    CMD_KEYBOARD_REPORT = 0x02,
    CMD_MOUSE_REPORT    = 0x03,
    CMD_RELEASE_ALL     = 0x04,
    CMD_GET_STATUS      = 0x05,
    CMD_RESET_BLE       = 0x06,

    RSP_ACK             = 0x81,
    RSP_NACK            = 0x82,
    RSP_STATUS          = 0x83,
    EVT_BLE_STATE       = 0x90
};

static inline uint16_t dx_crc16_ccitt(const uint8_t* data, size_t len) {
    uint16_t crc = 0xFFFF;
    for (size_t i = 0; i < len; ++i) {
        crc ^= (uint16_t)data[i] << 8;
        for (uint8_t b = 0; b < 8; ++b) {
            if (crc & 0x8000) {
                crc = (uint16_t)((crc << 1) ^ 0x1021);
            } else {
                crc = (uint16_t)(crc << 1);
            }
        }
    }
    return crc;
}
