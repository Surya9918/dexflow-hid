/*
 * Native C++ Adversarial & Boundary Test Suite for ESP32-S3 Receive-Buffer Parser
 * Compiled with -fsanitize=address,undefined to prove memory safety under adversarial serial streams.
 */

#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <vector>

#include "../firmware/esp32s3_dexflow_hid/protocol.h"
#include "../firmware/esp32s3_dexflow_hid/serial_parser.h"

struct CaptureContext {
    uint32_t callback_count = 0;
    uint32_t nack_count = 0;
    uint8_t last_type = 0;
    uint8_t last_seq = 0;
    uint8_t last_len = 0;
    uint8_t last_payload[DX_MAX_PAYLOAD] = {0};
};

static void capture_frame(uint8_t msgType, uint8_t seq, const uint8_t* payload, uint8_t len, void* userCtx) {
    CaptureContext* ctx = static_cast<CaptureContext*>(userCtx);
    assert(len <= DX_MAX_PAYLOAD);
    ctx->callback_count++;
    ctx->last_type = msgType;
    ctx->last_seq = seq;
    ctx->last_len = len;
    if (len > 0) {
        memcpy(ctx->last_payload, payload, len);
    }
}

static void capture_nack(uint8_t /*seq*/, uint8_t /*errCode*/, void* userCtx) {
    CaptureContext* ctx = static_cast<CaptureContext*>(userCtx);
    ctx->nack_count++;
}

static std::vector<uint8_t> build_valid_frame(uint8_t msgType, uint8_t seq, const uint8_t* payload, uint8_t len) {
    std::vector<uint8_t> out(6 + len + 2);
    out[0] = DX_MAGIC_1;
    out[1] = DX_MAGIC_2;
    out[2] = DX_VERSION;
    out[3] = msgType;
    out[4] = seq;
    out[5] = len;
    if (len > 0) {
        memcpy(&out[6], payload, len);
    }
    uint16_t crc = dx_crc16_ccitt(out.data(), 6 + len);
    out[6 + len] = (uint8_t)((crc >> 8) & 0xFF);
    out[6 + len + 1] = (uint8_t)(crc & 0xFF);
    return out;
}

int main() {
    DxSerialParser parser;
    CaptureContext ctx;

    // 1. Test exact 128-byte buffer boundary and max 64-byte payload (72-byte total frame)
    dx_parser_init(&parser);
    uint8_t max_payload[DX_MAX_PAYLOAD];
    for (uint8_t i = 0; i < DX_MAX_PAYLOAD; ++i) {
        max_payload[i] = (uint8_t)(i ^ 0x5A);
    }
    auto max_frame = build_valid_frame(CMD_PING, 77, max_payload, DX_MAX_PAYLOAD);
    assert(max_frame.size() == 72);

    // Pre-fill 120 bytes of partial/fake headers before the 72-byte max frame (total 192 bytes > 128 cap)
    for (int i = 0; i < 60; ++i) {
        dx_parser_feed_byte(&parser, DX_MAGIC_1, capture_frame, capture_nack, &ctx);
        dx_parser_feed_byte(&parser, DX_MAGIC_2, capture_frame, capture_nack, &ctx);
        assert(parser.len <= DX_RX_BUF_CAP);
    }
    for (uint8_t b : max_frame) {
        dx_parser_feed_byte(&parser, b, capture_frame, capture_nack, &ctx);
        assert(parser.len <= DX_RX_BUF_CAP);
    }
    assert(ctx.callback_count == 1);
    assert(ctx.last_seq == 77);
    assert(ctx.last_len == DX_MAX_PAYLOAD);
    assert(memcmp(ctx.last_payload, max_payload, DX_MAX_PAYLOAD) == 0);

    // 2. Adversarial attack: Fake headers claiming 64-byte payload with embedded 0x44 0x58 magic bytes
    dx_parser_init(&parser);
    ctx = CaptureContext{};
    uint8_t poison_header[6] = {DX_MAGIC_1, DX_MAGIC_2, DX_VERSION, CMD_KEYBOARD_REPORT, 99, 64};
    for (int repeat = 0; repeat < 25; ++repeat) {
        for (uint8_t b : poison_header) {
            dx_parser_feed_byte(&parser, b, capture_frame, capture_nack, &ctx);
            assert(parser.len <= DX_RX_BUF_CAP);
        }
    }
    // Follow immediately with a valid 8-byte keyboard report
    uint8_t kbd_rep[8] = {0x02, 0x00, 0x04, 0x05, 0x00, 0x00, 0x00, 0x00};
    auto valid_kbd = build_valid_frame(CMD_KEYBOARD_REPORT, 101, kbd_rep, 8);
    for (uint8_t b : valid_kbd) {
        dx_parser_feed_byte(&parser, b, capture_frame, capture_nack, &ctx);
        assert(parser.len <= DX_RX_BUF_CAP);
    }
    assert(ctx.callback_count == 1);
    assert(ctx.last_seq == 101);
    assert(ctx.last_len == 8);
    assert(memcmp(ctx.last_payload, kbd_rep, 8) == 0);

    // 3. Adversarial fuzzing: 200,000 pseudo-random & boundary-biased bytes followed by valid release_all
    uint32_t seed = 0xC0FFEE12u;
    for (int i = 0; i < 200000; ++i) {
        seed = seed * 1664525u + 1013904223u;
        uint8_t b = (uint8_t)(seed >> 24);
        if ((i % 17) == 0) b = DX_MAGIC_1;
        if ((i % 17) == 1) b = DX_MAGIC_2;
        if ((i % 17) == 2) b = DX_VERSION;
        dx_parser_feed_byte(&parser, b, capture_frame, capture_nack, &ctx);
        assert(parser.len <= DX_RX_BUF_CAP);
    }
    uint32_t before_valid = ctx.callback_count;
    auto release_frame = build_valid_frame(CMD_RELEASE_ALL, 250, nullptr, 0);
    for (uint8_t b : release_frame) {
        dx_parser_feed_byte(&parser, b, capture_frame, capture_nack, &ctx);
        assert(parser.len <= DX_RX_BUF_CAP);
    }
    assert(ctx.callback_count == before_valid + 1);
    assert(ctx.last_type == CMD_RELEASE_ALL);
    assert(ctx.last_seq == 250);
    assert(ctx.last_len == 0);

    printf("ESP32-S3 adversarial firmware parser tests PASSED (frames_ok=%u, crc_errors=%u, framing_errors=%u)\n",
           parser.frames_ok, parser.crc_errors, parser.framing_errors);
    return 0;
}
