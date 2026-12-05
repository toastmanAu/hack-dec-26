#include "plug.h"
#include "hmac_sha256.h"
#include <string.h>

/* Frame offsets (all integers big-endian):
 *   common : ver(1) type(1) plug_id(2)
 *   CMD    : ... op(1) arg(4) nonce(16) tag(16)
 *   RESULT : ... code(1) remaining(4) nonce(16) tag(16)                    */
enum { OFF_VER = 0, OFF_TYPE = 1, OFF_ID = 2, OFF_OP = 4, OFF_ARG = 5, OFF_NONCE = 9, OFF_TAG = 25 };

static void put_u32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v >> 24); p[1] = (uint8_t)(v >> 16); p[2] = (uint8_t)(v >> 8); p[3] = (uint8_t)v;
}
static uint32_t get_u32(const uint8_t *p) {
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

/* tag = HMAC(key, prefix ‖ ver ‖ plug_id ‖ op-or-code ‖ arg-or-remaining ‖ nonce)[:16].
 * The prefix ('C' or 'R') keeps a command tag from ever being valid as a result tag. */
static void frame_tag(const plug *p, char prefix, const uint8_t *frame, uint8_t tag[PP_TAG_LEN]) {
    uint8_t msg[1 + 1 + 2 + 1 + 4 + PP_NONCE_LEN], mac[32];
    msg[0] = (uint8_t)prefix;
    msg[1] = frame[OFF_VER];
    memcpy(msg + 2, frame + OFF_ID, 2 + 1 + 4 + PP_NONCE_LEN);   /* id, op, arg, nonce are contiguous */
    oc_hmac_sha256(p->key, sizeof p->key, msg, sizeof msg, mac);
    memcpy(tag, mac, PP_TAG_LEN);
}

static void header(const plug *p, uint8_t type, uint8_t *out) {
    out[OFF_VER] = PP_VER; out[OFF_TYPE] = type;
    out[OFF_ID] = (uint8_t)(p->id >> 8); out[OFF_ID + 1] = (uint8_t)p->id;
}

void plug_init(plug *p, uint16_t id, const uint8_t key[32]) {
    memset(p, 0, sizeof *p);
    p->id = id;
    memcpy(p->key, key, 32);
    ot_init(&p->timer);
}

static size_t on_hello(plug *p, uint64_t now_us, uint8_t *out, plug_rng rng) {
    rng(p->nonce, PP_NONCE_LEN);          /* replaces any outstanding challenge */
    p->nonce_live = 1;
    p->nonce_at_us = now_us;
    header(p, PP_NONCE, out);
    memcpy(out + 4, p->nonce, PP_NONCE_LEN);
    return PP_NONCE_FRAME_LEN;
}

static size_t on_cmd(plug *p, uint64_t now_us, const uint8_t *in, uint8_t *out) {
    uint8_t want[PP_TAG_LEN];
    /* Single use: the challenge is spent by the first CMD, valid or not. */
    int live = p->nonce_live && (now_us - p->nonce_at_us) < PP_NONCE_TTL_US;
    p->nonce_live = 0;

    frame_tag(p, 'C', in, want);
    /* Evaluate both compares always, so timing does not show which one failed. */
    int nonce_ok = oc_ct_equal(in + OFF_NONCE, p->nonce, PP_NONCE_LEN);
    int tag_ok = oc_ct_equal(in + OFF_TAG, want, PP_TAG_LEN);
    if (!(live & nonce_ok & tag_ok)) { p->rejected++; return 0; }

    uint8_t code;
    switch (in[OFF_OP]) {
    case PP_OP_UNLOCK: code = (uint8_t)ot_unlock(&p->timer, now_us, get_u32(in + OFF_ARG)); break;
    case PP_OP_LOCK:   ot_lock(&p->timer); code = OT_OK; break;
    case PP_OP_STATUS: code = OT_OK; break;
    default:           code = PP_BAD_OP; break;
    }

    header(p, PP_RESULT, out);
    out[OFF_OP] = code;
    put_u32(out + OFF_ARG, ot_remaining_s(&p->timer, now_us));
    memcpy(out + OFF_NONCE, in + OFF_NONCE, PP_NONCE_LEN);
    frame_tag(p, 'R', out, out + OFF_TAG);
    return PP_RESULT_LEN;
}

size_t plug_handle(plug *p, uint64_t now_us, const uint8_t *in, size_t in_len,
                   uint8_t *out, plug_rng rng) {
    if (in_len < PP_HELLO_LEN || in[OFF_VER] != PP_VER) return 0;
    if ((uint16_t)(in[OFF_ID] << 8 | in[OFF_ID + 1]) != p->id) return 0;   /* not for us */
    if (in[OFF_TYPE] == PP_HELLO && in_len == PP_HELLO_LEN) return on_hello(p, now_us, out, rng);
    if (in[OFF_TYPE] == PP_CMD && in_len == PP_CMD_LEN) return on_cmd(p, now_us, in, out);
    return 0;
}
