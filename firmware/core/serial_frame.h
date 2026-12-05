/* USB serial framing between the Pi and the gateway dongle (docs/protocol.md):
 *   A5 5A | len | type | payload[len] | crc16 (big-endian, CCITT-FALSE over len..payload)
 * The dongle's USB port also carries boot-ROM text after a reset, so the reader
 * must find frames inside arbitrary bytes and drop anything whose CRC is wrong. */
#ifndef SERIAL_FRAME_H
#define SERIAL_FRAME_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

#define SF_MAX_PAYLOAD 255
#define SF_OVERHEAD    6
#define SF_PING        0x01   /* host -> dongle: (empty) */
#define SF_TX          0x02   /* host -> dongle: mac[6] radio-frame */
#define SF_PONG        0x81   /* dongle -> host: fw_version(1) mac[6] channel(1) */
#define SF_TX_STATUS   0x82   /* dongle -> host: mac[6] delivered(1) */
#define SF_RX          0x83   /* dongle -> host: mac[6] rssi(int8) radio-frame */

uint16_t sf_crc16(const uint8_t *p, size_t n);
/* Write one frame into out (>= len + SF_OVERHEAD bytes). Returns its size. */
size_t   sf_encode(uint8_t type, const uint8_t *payload, uint8_t len, uint8_t *out);

typedef struct {
    uint8_t state, len, type, pos;
    uint8_t payload[SF_MAX_PAYLOAD];
    uint8_t crc_hi;
} sf_reader;

void sf_reader_init(sf_reader *r);
/* Feed one byte. Returns 1 when a complete, CRC-valid frame is ready in
 * r->type / r->payload / r->len (valid until the next call). */
int  sf_feed(sf_reader *r, uint8_t byte);

#ifdef __cplusplus
}
#endif
#endif
