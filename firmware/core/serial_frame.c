#include "serial_frame.h"
#include <string.h>

enum { ST_SOF1, ST_SOF2, ST_LEN, ST_TYPE, ST_PAYLOAD, ST_CRC_HI, ST_CRC_LO };

static uint16_t crc_step(uint16_t crc, uint8_t b) {
    crc ^= (uint16_t)b << 8;
    for (int i = 0; i < 8; i++) crc = (crc & 0x8000) ? (uint16_t)(crc << 1) ^ 0x1021 : (uint16_t)(crc << 1);
    return crc;
}

uint16_t sf_crc16(const uint8_t *p, size_t n) {
    uint16_t crc = 0xFFFF;
    for (size_t i = 0; i < n; i++) crc = crc_step(crc, p[i]);
    return crc;
}

size_t sf_encode(uint8_t type, const uint8_t *payload, uint8_t len, uint8_t *out) {
    out[0] = 0xA5; out[1] = 0x5A; out[2] = len; out[3] = type;
    if (len) memcpy(out + 4, payload, len);
    uint16_t crc = sf_crc16(out + 2, (size_t)len + 2);
    out[4 + len] = (uint8_t)(crc >> 8); out[5 + len] = (uint8_t)crc;
    return (size_t)len + SF_OVERHEAD;
}

void sf_reader_init(sf_reader *r) { memset(r, 0, sizeof *r); }

int sf_feed(sf_reader *r, uint8_t b) {
    switch (r->state) {
    case ST_SOF1: if (b == 0xA5) r->state = ST_SOF2; break;
    case ST_SOF2: r->state = (b == 0x5A) ? ST_LEN : (b == 0xA5) ? ST_SOF2 : ST_SOF1; break;
    case ST_LEN:  r->len = b; r->state = ST_TYPE; break;
    case ST_TYPE: r->type = b; r->pos = 0; r->state = r->len ? ST_PAYLOAD : ST_CRC_HI; break;
    case ST_PAYLOAD:
        r->payload[r->pos++] = b;
        if (r->pos == r->len) r->state = ST_CRC_HI;
        break;
    case ST_CRC_HI: r->crc_hi = b; r->state = ST_CRC_LO; break;
    case ST_CRC_LO: {
        uint16_t crc = crc_step(crc_step(0xFFFF, r->len), r->type);
        for (uint8_t i = 0; i < r->len; i++) crc = crc_step(crc, r->payload[i]);
        r->state = ST_SOF1;
        return crc == (uint16_t)(r->crc_hi << 8 | b);
    }
    }
    return 0;
}
