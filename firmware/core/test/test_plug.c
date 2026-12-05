#include "t.h"
#include "vectors.h"
#include "../plug.h"

#define S 1000000ull
static const uint64_t T0 = 7 * S;

/* Deterministic "random": hands out the vector nonce first, then counts up. */
static uint8_t rng_next;
static void rng_reset(void) { rng_next = 0xA0; }
static void test_rng(uint8_t *out, size_t n) { for (size_t i = 0; i < n; i++) out[i] = rng_next++; }

static plug P;
static uint8_t out[PP_MAX_FRAME];
static void setup(void) {
    uint8_t key[32]; unhex(V_KEY, key);
    plug_init(&P, V_PLUG_ID, key);
    rng_reset();
}
static size_t feed_hex(uint64_t now, const char *hex) {
    uint8_t in[64]; int n = unhex(hex, in);
    return plug_handle(&P, now, in, (size_t)n, out, test_rng);
}
static int out_is(const char *hex, size_t n) {
    uint8_t want[64]; size_t wn = (size_t)unhex(hex, want);
    return n == wn && memcmp(out, want, n) == 0;
}
static size_t hello(uint64_t now) { return feed_hex(now, V_HELLO); }

static void hello_returns_nonce_frame(void) {
    setup();
    CHECK(out_is(V_NONCE_FRAME, hello(T0)));
}
static void valid_unlock_matches_vector_and_switches_on(void) {
    setup(); hello(T0);
    size_t n = feed_hex(T0, V_CMD_UNLOCK_30);
    CHECK(out_is(V_RESULT_OK_30, n));
    CHECK_EQ(ot_tick(&P.timer, T0), 1);
}
static void same_cmd_replayed_is_rejected_and_changes_nothing(void) {
    setup(); hello(T0);
    feed_hex(T0, V_CMD_UNLOCK_30);
    CHECK_EQ(feed_hex(T0 + 1000, V_CMD_UNLOCK_30), 0);          /* radio duplicate */
    CHECK_EQ(ot_remaining_s(&P.timer, T0), 30);                 /* not 60 */
    CHECK_EQ(P.rejected, 1);
}
static void replay_after_a_fresh_hello_is_rejected(void) {
    setup(); hello(T0);
    feed_hex(T0, V_CMD_UNLOCK_30);
    hello(T0 + S);                                              /* new nonce a0+16.. */
    CHECK_EQ(feed_hex(T0 + S, V_CMD_UNLOCK_30), 0);             /* captured frame, old nonce */
    CHECK_EQ(ot_remaining_s(&P.timer, T0), 30);
}
static void cmd_without_hello_is_rejected(void) {
    setup();
    CHECK_EQ(feed_hex(T0, V_CMD_UNLOCK_30), 0);
    CHECK_EQ(ot_tick(&P.timer, T0), 0);
}
static void wrong_tag_is_rejected_and_burns_the_nonce(void) {
    setup(); hello(T0);
    uint8_t in[64]; int n = unhex(V_CMD_UNLOCK_30, in);
    in[n - 1] ^= 1;
    CHECK_EQ(plug_handle(&P, T0, in, (size_t)n, out, test_rng), 0);
    CHECK_EQ(ot_tick(&P.timer, T0), 0);
    /* the nonce was single-use: the genuine frame no longer works either */
    CHECK_EQ(feed_hex(T0, V_CMD_UNLOCK_30), 0);
    CHECK_EQ(ot_tick(&P.timer, T0), 0);
}
static void tampered_arg_is_rejected(void) {
    setup(); hello(T0);
    uint8_t in[64]; int n = unhex(V_CMD_UNLOCK_30, in);
    in[8] = 0xFF;                                               /* 30 s -> 255 s, old tag */
    CHECK_EQ(plug_handle(&P, T0, in, (size_t)n, out, test_rng), 0);
    CHECK_EQ(ot_tick(&P.timer, T0), 0);
}
static void tampered_op_is_rejected(void) {
    /* status frame for nonce A, op byte flipped to LOCK: must not stop the session */
    setup(); hello(T0); feed_hex(T0, V_CMD_UNLOCK_30);
    rng_reset(); hello(T0 + S);                                 /* nonce A again */
    uint8_t in[64]; int n = unhex(V_CMD_STATUS, in);
    in[4] = PP_OP_LOCK;
    CHECK_EQ(plug_handle(&P, T0 + S, in, (size_t)n, out, test_rng), 0);
    CHECK_EQ(ot_tick(&P.timer, T0 + S), 1);
}
static void other_plug_id_is_ignored_without_burning_nonce(void) {
    setup(); hello(T0);
    uint8_t in[64]; int n = unhex(V_CMD_UNLOCK_30, in);
    in[3] = 2;                                                  /* addressed to plug 2 */
    CHECK_EQ(plug_handle(&P, T0, in, (size_t)n, out, test_rng), 0);
    CHECK_EQ(P.rejected, 0);
    CHECK(out_is(V_RESULT_OK_30, feed_hex(T0, V_CMD_UNLOCK_30)));   /* ours still works */
    uint8_t h[4]; unhex(V_HELLO, h); h[3] = 2;
    CHECK_EQ(plug_handle(&P, T0, h, 4, out, test_rng), 0);      /* HELLO for plug 2: silent */
}
static void nonce_expires_after_ttl(void) {
    setup(); hello(T0);
    CHECK_EQ(feed_hex(T0 + PP_NONCE_TTL_US, V_CMD_UNLOCK_30), 0);
    CHECK_EQ(ot_tick(&P.timer, T0 + PP_NONCE_TTL_US), 0);
}
static void nonce_valid_just_inside_ttl(void) {
    setup(); hello(T0);
    CHECK(feed_hex(T0 + PP_NONCE_TTL_US - 1, V_CMD_UNLOCK_30) == PP_RESULT_LEN);
}
static void new_hello_invalidates_previous_nonce(void) {
    setup(); hello(T0);
    hello(T0);                                                  /* second challenge replaces A */
    CHECK_EQ(feed_hex(T0, V_CMD_UNLOCK_30), 0);
    CHECK_EQ(ot_tick(&P.timer, T0), 0);
}
static void forged_lock_does_not_stop_a_session(void) {
    setup(); hello(T0); feed_hex(T0, V_CMD_UNLOCK_30);
    hello(T0 + S);                                              /* live nonce is NOT A */
    CHECK_EQ(feed_hex(T0 + S, V_CMD_LOCK), 0);                  /* lock tagged for nonce A */
    uint8_t in[64]; int n = unhex(V_CMD_LOCK, in);
    memset(in + n - PP_TAG_LEN, 0, PP_TAG_LEN);                 /* and one with no tag at all */
    hello(T0 + S);
    CHECK_EQ(plug_handle(&P, T0 + S, in, (size_t)n, out, test_rng), 0);
    CHECK_EQ(ot_tick(&P.timer, T0 + S), 1);
    CHECK_EQ(ot_remaining_s(&P.timer, T0 + S), 29);
}
static void authenticated_lock_stops_the_session(void) {
    setup(); hello(T0); feed_hex(T0, V_CMD_UNLOCK_30);
    rng_reset(); hello(T0 + S);
    CHECK(out_is(V_RESULT_OK_0, feed_hex(T0 + S, V_CMD_LOCK)));
    CHECK_EQ(ot_tick(&P.timer, T0 + S), 0);
}
static void status_reports_remaining_and_changes_nothing(void) {
    setup(); hello(T0);
    CHECK(out_is(V_RESULT_OK_0, feed_hex(T0, V_CMD_STATUS)));
    rng_reset(); hello(T0); feed_hex(T0, V_CMD_UNLOCK_30);
    rng_reset(); hello(T0);
    CHECK(out_is(V_RESULT_OK_30, feed_hex(T0, V_CMD_STATUS)));
    CHECK_EQ(ot_remaining_s(&P.timer, T0), 30);
}
static void refusal_is_authenticated_and_reports_unchanged_time(void) {
    setup();
    ot_unlock(&P.timer, T0, OT_MAX_UNLOCK_S); ot_unlock(&P.timer, T0, OT_MAX_UNLOCK_S);
    hello(T0);
    CHECK(out_is(V_RESULT_OVER_TOTAL_28800, feed_hex(T0, V_CMD_UNLOCK_30)));
}
static void malformed_frames_are_ignored(void) {
    setup(); hello(T0);
    uint8_t in[64]; int n = unhex(V_CMD_UNLOCK_30, in);
    CHECK_EQ(plug_handle(&P, T0, in, (size_t)n - 1, out, test_rng), 0);   /* truncated */
    CHECK_EQ(plug_handle(&P, T0, in, (size_t)n + 1, out, test_rng), 0);   /* trailing byte */
    CHECK_EQ(plug_handle(&P, T0, in, 0, out, test_rng), 0);
    in[0] = 2; CHECK_EQ(plug_handle(&P, T0, in, (size_t)n, out, test_rng), 0);   /* version */
    in[0] = 1; in[1] = 9; CHECK_EQ(plug_handle(&P, T0, in, (size_t)n, out, test_rng), 0);
    /* a RESULT or NONCE frame arriving at a plug is not a command */
    CHECK_EQ(feed_hex(T0, V_RESULT_OK_30), 0);
    CHECK_EQ(feed_hex(T0, V_NONCE_FRAME), 0);
    CHECK_EQ(P.rejected, 0);
    CHECK(out_is(V_RESULT_OK_30, feed_hex(T0, V_CMD_UNLOCK_30)));   /* none of it burned the nonce */
}

T_MAIN_BEGIN
    RUN(hello_returns_nonce_frame);
    RUN(valid_unlock_matches_vector_and_switches_on);
    RUN(same_cmd_replayed_is_rejected_and_changes_nothing);
    RUN(replay_after_a_fresh_hello_is_rejected);
    RUN(cmd_without_hello_is_rejected);
    RUN(wrong_tag_is_rejected_and_burns_the_nonce);
    RUN(tampered_arg_is_rejected);
    RUN(tampered_op_is_rejected);
    RUN(other_plug_id_is_ignored_without_burning_nonce);
    RUN(nonce_expires_after_ttl);
    RUN(nonce_valid_just_inside_ttl);
    RUN(new_hello_invalidates_previous_nonce);
    RUN(forged_lock_does_not_stop_a_session);
    RUN(authenticated_lock_stops_the_session);
    RUN(status_reports_remaining_and_changes_nothing);
    RUN(refusal_is_authenticated_and_reports_unchanged_time);
    RUN(malformed_frames_are_ignored);
T_MAIN_END
