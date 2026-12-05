/* Plug-side radio protocol (design §4.1, wire layout in docs/protocol.md).
 * Takes one received frame, returns the reply frame (if any). Pure logic:
 * clock and randomness are passed in, so it runs unchanged in host tests. */
#ifndef PLUG_H
#define PLUG_H
#include <stddef.h>
#include <stdint.h>
#include "outlet_timer.h"
#ifdef __cplusplus
extern "C" {
#endif

#define PP_VER        1
#define PP_HELLO      1
#define PP_NONCE      2
#define PP_CMD        3
#define PP_RESULT     4
#define PP_OP_UNLOCK  1
#define PP_OP_LOCK    2
#define PP_OP_STATUS  3
#define PP_BAD_OP     5          /* result code: authenticated, but an unknown op */
#define PP_NONCE_LEN  16
#define PP_TAG_LEN    16
#define PP_HELLO_LEN  4
#define PP_NONCE_FRAME_LEN 20
#define PP_CMD_LEN    41
#define PP_RESULT_LEN 41
#define PP_MAX_FRAME  41
#define PP_NONCE_TTL_US 5000000ull

typedef void (*plug_rng)(uint8_t *out, size_t n);

typedef struct {
    uint16_t     id;
    uint8_t      key[32];
    uint8_t      nonce[PP_NONCE_LEN];
    int          nonce_live;          /* 1 while a challenge is outstanding */
    uint64_t     nonce_at_us;
    uint32_t     rejected;            /* count of CMDs that failed auth (for the display/log) */
    outlet_timer timer;
} plug;

void   plug_init(plug *p, uint16_t id, const uint8_t key[32]);
/* Handle one frame. Writes a reply into out (>= PP_MAX_FRAME bytes) and returns its
 * length, or 0 for "send nothing". A CMD that fails authentication gets no reply. */
size_t plug_handle(plug *p, uint64_t now_us, const uint8_t *in, size_t in_len,
                   uint8_t *out, plug_rng rng);

#ifdef __cplusplus
}
#endif
#endif
