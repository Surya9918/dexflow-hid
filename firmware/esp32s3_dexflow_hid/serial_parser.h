#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include "protocol.h"

#define DX_RX_BUF_CAP 128
#define DX_MIN_FRAME_LEN 8
#define DX_MAX_FRAME_LEN (6 + DX_MAX_PAYLOAD + 2)

typedef void (*DxFrameCallback)(uint8_t msgType, uint8_t seq, const uint8_t* payload, uint8_t len, void* userCtx);
typedef void (*DxNackCallback)(uint8_t seq, uint8_t errCode, void* userCtx);

struct DxSerialParser {
    uint8_t buf[DX_RX_BUF_CAP];
    size_t len;
    uint32_t frames_ok;
    uint32_t crc_errors;
    uint32_t framing_errors;
    uint32_t overflow_drops;
};

static inline void dx_parser_init(DxSerialParser* p) {
    memset(p, 0, sizeof(DxSerialParser));
}

static inline bool dx_is_valid_type_and_len(uint8_t msgType, uint8_t payloadLen) {
    if (payloadLen > DX_MAX_PAYLOAD) {
        return false;
    }
    switch (msgType) {
        case CMD_PING:
            return payloadLen <= DX_MAX_PAYLOAD;
        case CMD_KEYBOARD_REPORT:
            return payloadLen == 8;
        case CMD_MOUSE_REPORT:
            return payloadLen == 7;
        case CMD_RELEASE_ALL:
        case CMD_GET_STATUS:
        case CMD_RESET_BLE:
            return payloadLen == 0;
        case RSP_ACK:
        case RSP_NACK:
        case RSP_STATUS:
        case EVT_BLE_STATE:
            return payloadLen <= 16;
        default:
            return false;
    }
}

static inline void dx_parser_feed_byte(
    DxSerialParser* p,
    uint8_t byte_in,
    DxFrameCallback on_frame,
    DxNackCallback on_nack,
    void* user_ctx
) {
    if (p->len < DX_RX_BUF_CAP) {
        p->buf[p->len++] = byte_in;
    } else {
        // Hard capacity guard: shift 1 byte left and record overflow drop
        p->overflow_drops++;
        memmove(p->buf, p->buf + 1, DX_RX_BUF_CAP - 1);
        p->buf[DX_RX_BUF_CAP - 1] = byte_in;
        p->len = DX_RX_BUF_CAP;
    }

    while (p->len >= DX_MIN_FRAME_LEN) {
        // Resynchronize to Magic Header 0x44 0x58 ('D', 'X')
        if (p->buf[0] != DX_MAGIC_1 || p->buf[1] != DX_MAGIC_2) {
            p->framing_errors++;
            memmove(p->buf, p->buf + 1, p->len - 1);
            p->len--;
            continue;
        }

        uint8_t ver = p->buf[2];
        uint8_t msgType = p->buf[3];
        uint8_t seq = p->buf[4];
        uint8_t payloadLen = p->buf[5];

        if (ver != DX_VERSION || !dx_is_valid_type_and_len(msgType, payloadLen)) {
            p->framing_errors++;
            memmove(p->buf, p->buf + 1, p->len - 1);
            p->len--;
            continue;
        }

        size_t totalFrameLen = 6u + (size_t)payloadLen + 2u;
        if (totalFrameLen > DX_RX_BUF_CAP) {
            p->framing_errors++;
            memmove(p->buf, p->buf + 1, p->len - 1);
            p->len--;
            continue;
        }

        if (p->len < totalFrameLen) {
            // Wait for remaining frame bytes
            break;
        }

        uint16_t expectedCrc = ((uint16_t)p->buf[6 + payloadLen] << 8) | (uint16_t)p->buf[6 + payloadLen + 1];
        uint16_t actualCrc = dx_crc16_ccitt(p->buf, 6u + (size_t)payloadLen);

        if (actualCrc == expectedCrc) {
            uint8_t payloadCopy[DX_MAX_PAYLOAD];
            if (payloadLen > 0) {
                memcpy(payloadCopy, &p->buf[6], payloadLen);
            }
            size_t remaining = p->len - totalFrameLen;
            if (remaining > 0) {
                memmove(p->buf, p->buf + totalFrameLen, remaining);
            }
            p->len = remaining;
            p->frames_ok++;
            if (on_frame != nullptr) {
                on_frame(msgType, seq, payloadCopy, payloadLen, user_ctx);
            }
        } else {
            p->crc_errors++;
            if (on_nack != nullptr) {
                on_nack(seq, 0x01, user_ctx);
            }
            memmove(p->buf, p->buf + 1, p->len - 1);
            p->len--;
        }
    }
}
