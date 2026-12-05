#include "t.h"
#include "vectors.h"
#include "../serial_frame.h"

static sf_reader R;
static int feed_all(const uint8_t *p, int n) {     /* returns number of frames completed */
    int frames = 0;
    for (int i = 0; i < n; i++) frames += sf_feed(&R, p[i]);
    return frames;
}

static void crc_matches_ccitt_false_check_value(void) {
    CHECK_EQ(sf_crc16((const uint8_t *)"123456789", 9), V_CRC_123456789);
}
static void encode_matches_vectors(void) {
    uint8_t want[64], got[64], inner[64];
    int wn = unhex(V_SER_PING, want);
    CHECK_EQ(sf_encode(SF_PING, NULL, 0, got), wn);
    CHECK(memcmp(got, want, (size_t)wn) == 0);
    wn = unhex(V_SER_TX_HELLO, want);
    memcpy(inner, want + 4, (size_t)wn - SF_OVERHEAD);          /* payload from the vector */
    CHECK_EQ(sf_encode(SF_TX, inner, (uint8_t)(wn - SF_OVERHEAD), got), wn);
    CHECK(memcmp(got, want, (size_t)wn) == 0);
}
static void reader_decodes_a_vector_frame(void) {
    uint8_t f[64]; int n = unhex(V_SER_RX_NONCE, f);
    sf_reader_init(&R);
    CHECK_EQ(feed_all(f, n - 1), 0);                            /* not ready until the last byte */
    CHECK_EQ(sf_feed(&R, f[n - 1]), 1);
    CHECK_EQ(R.type, SF_RX);
    CHECK_EQ(R.len, n - SF_OVERHEAD);
    CHECK(memcmp(R.payload, f + 4, R.len) == 0);
}
static void reader_finds_frame_after_boot_noise(void) {
    const char *noise = "ESP-ROM:esp32s3-20210327\r\n\xa5 rst:0x15 \xa5\xa5";  /* includes stray A5s */
    uint8_t f[64]; int n = unhex(V_SER_PING, f);
    sf_reader_init(&R);
    CHECK_EQ(feed_all((const uint8_t *)noise, (int)strlen(noise)), 0);
    CHECK_EQ(feed_all(f, n), 1);
    CHECK_EQ(R.type, SF_PING);
}
static void bad_crc_is_dropped_and_next_frame_still_decodes(void) {
    uint8_t f[64]; int n = unhex(V_SER_RX_NONCE, f);
    sf_reader_init(&R);
    f[10] ^= 0x01;                                              /* corrupt a payload byte */
    CHECK_EQ(feed_all(f, n), 0);
    f[10] ^= 0x01;
    CHECK_EQ(feed_all(f, n), 1);
}
static void two_frames_back_to_back(void) {
    uint8_t a[64], b[64]; int an = unhex(V_SER_PING, a), bn = unhex(V_SER_TX_HELLO, b);
    sf_reader_init(&R);
    CHECK_EQ(feed_all(a, an), 1);
    CHECK_EQ(feed_all(b, bn), 1);
    CHECK_EQ(R.type, SF_TX);
}
static void truncated_frame_does_not_swallow_the_next(void) {
    /* A frame cut off mid-payload (dongle reset), then a clean one. The reader may lose
     * the bytes it mistook for payload, but must recover by the frame after. */
    uint8_t a[64], b[64]; int an = unhex(V_SER_RX_NONCE, a), bn = unhex(V_SER_PING, b);
    sf_reader_init(&R);
    feed_all(a, an - 10);
    int got = feed_all(b, bn) + feed_all(b, bn) + feed_all(b, bn) + feed_all(b, bn) + feed_all(b, bn);
    CHECK(got >= 3);
    CHECK_EQ(R.type, SF_PING);
}
static void max_length_payload_round_trips(void) {
    uint8_t p[SF_MAX_PAYLOAD], f[SF_MAX_PAYLOAD + SF_OVERHEAD];
    for (int i = 0; i < SF_MAX_PAYLOAD; i++) p[i] = (uint8_t)(i * 7);
    size_t n = sf_encode(SF_RX, p, SF_MAX_PAYLOAD, f);
    sf_reader_init(&R);
    CHECK_EQ(feed_all(f, (int)n), 1);
    CHECK_EQ(R.len, SF_MAX_PAYLOAD);
    CHECK(memcmp(R.payload, p, SF_MAX_PAYLOAD) == 0);
}

T_MAIN_BEGIN
    RUN(crc_matches_ccitt_false_check_value); RUN(encode_matches_vectors);
    RUN(reader_decodes_a_vector_frame); RUN(reader_finds_frame_after_boot_noise);
    RUN(bad_crc_is_dropped_and_next_frame_still_decodes); RUN(two_frames_back_to_back);
    RUN(truncated_frame_does_not_swallow_the_next); RUN(max_length_payload_round_trips);
T_MAIN_END
