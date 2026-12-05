#include "t.h"
#include "../outlet_timer.h"

#define S 1000000ull
static const uint64_t T0 = 5 * S;   /* arbitrary boot-relative start */

static void boots_off(void) {
    outlet_timer t; ot_init(&t);
    CHECK_EQ(ot_tick(&t, 0), 0);
    CHECK_EQ(ot_remaining_s(&t, 0), 0);
}
static void runs_exactly_the_paid_time(void) {
    outlet_timer t; ot_init(&t);
    CHECK_EQ(ot_unlock(&t, T0, 30), OT_OK);
    CHECK_EQ(ot_tick(&t, T0), 1);
    CHECK_EQ(ot_tick(&t, T0 + 30 * S - 1000), 1);   /* on 1 ms before the deadline */
    CHECK_EQ(ot_tick(&t, T0 + 30 * S), 0);          /* off at the deadline */
}
static void topup_extends_not_resets(void) {
    outlet_timer t; ot_init(&t);
    ot_unlock(&t, T0, 30);
    CHECK_EQ(ot_unlock(&t, T0 + 10 * S, 30), OT_OK);
    CHECK_EQ(ot_remaining_s(&t, T0 + 10 * S), 50);
    CHECK_EQ(ot_tick(&t, T0 + 60 * S - 1000), 1);   /* 60 s in total from T0 */
    CHECK_EQ(ot_tick(&t, T0 + 60 * S), 0);
}
static void unlock_after_expiry_starts_from_now(void) {
    outlet_timer t; ot_init(&t);
    ot_unlock(&t, T0, 30);
    /* no tick in between: unlock itself must not build on the dead session */
    CHECK_EQ(ot_unlock(&t, T0 + 100 * S, 20), OT_OK);
    CHECK_EQ(ot_remaining_s(&t, T0 + 100 * S), 20);
    CHECK_EQ(ot_tick(&t, T0 + 120 * S), 0);
}
static void rejects_zero_and_never_switches_on(void) {
    outlet_timer t; ot_init(&t);
    CHECK_EQ(ot_unlock(&t, T0, 0), OT_ZERO);
    CHECK_EQ(ot_tick(&t, T0), 0);
}
static void rejects_oversize_and_never_switches_on(void) {
    outlet_timer t; ot_init(&t);
    CHECK_EQ(ot_unlock(&t, T0, OT_MAX_UNLOCK_S + 1), OT_TOO_LONG);
    CHECK_EQ(ot_tick(&t, T0), 0);
    CHECK_EQ(ot_unlock(&t, T0, 0xFFFFFFFFu), OT_TOO_LONG);   /* no overflow path */
    CHECK_EQ(ot_tick(&t, T0), 0);
    CHECK_EQ(ot_unlock(&t, T0, OT_MAX_UNLOCK_S), OT_OK);     /* the cap itself is allowed */
}
static void topup_past_total_cap_is_refused_unchanged(void) {
    outlet_timer t; ot_init(&t);
    ot_unlock(&t, T0, OT_MAX_UNLOCK_S);
    ot_unlock(&t, T0, OT_MAX_UNLOCK_S);                       /* exactly 8 h: allowed */
    CHECK_EQ(ot_remaining_s(&t, T0), OT_MAX_TOTAL_S);
    CHECK_EQ(ot_unlock(&t, T0, 1), OT_OVER_TOTAL);
    CHECK_EQ(ot_remaining_s(&t, T0), OT_MAX_TOTAL_S);         /* not trimmed, not changed */
    /* one second later there is exactly one second of room */
    CHECK_EQ(ot_unlock(&t, T0 + S, 2), OT_OVER_TOTAL);
    CHECK_EQ(ot_unlock(&t, T0 + S, 1), OT_OK);
    CHECK_EQ(ot_tick(&t, T0 + (uint64_t)OT_MAX_TOTAL_S * S + S - 1000), 1);
    CHECK_EQ(ot_tick(&t, T0 + (uint64_t)OT_MAX_TOTAL_S * S + S), 0);
}
static void survives_clock_wrap(void) {
    /* The 64-bit clock will not wrap in practice; this pins the unsigned-subtraction rule. */
    outlet_timer t; ot_init(&t);
    uint64_t near = UINT64_MAX - 10 * S;
    ot_unlock(&t, near, 30);
    CHECK_EQ(ot_tick(&t, near + 20 * S), 1);          /* now has wrapped past zero */
    CHECK_EQ(ot_remaining_s(&t, near + 20 * S), 10);
    CHECK_EQ(ot_tick(&t, near + 30 * S), 0);
}
static void expired_session_never_revives(void) {
    outlet_timer t; ot_init(&t);
    uint64_t near = UINT64_MAX - 40 * S;
    ot_unlock(&t, near, 30);
    CHECK_EQ(ot_tick(&t, near + 30 * S), 0);          /* expired just before the wrap */
    for (uint64_t d = 31 * S; d < 60 * S; d += 250000)   /* fine sweep across the wrap */
        CHECK_EQ(ot_tick(&t, near + d), 0);
    CHECK_EQ(ot_remaining_s(&t, near + 45 * S), 0);
}
static void lock_stops_immediately(void) {
    outlet_timer t; ot_init(&t);
    ot_unlock(&t, T0, 30);
    ot_lock(&t);
    CHECK_EQ(ot_tick(&t, T0 + S), 0);
    CHECK_EQ(ot_remaining_s(&t, T0 + S), 0);
}
static void remaining_rounds_up(void) {
    outlet_timer t; ot_init(&t);
    ot_unlock(&t, T0, 30);
    CHECK_EQ(ot_remaining_s(&t, T0 + 1), 30);          /* 29.999999 s left shows 30 */
    CHECK_EQ(ot_remaining_s(&t, T0 + 30 * S - 1), 1);
    CHECK_EQ(ot_remaining_s(&t, T0 + 30 * S), 0);
}

T_MAIN_BEGIN
    RUN(boots_off); RUN(runs_exactly_the_paid_time); RUN(topup_extends_not_resets);
    RUN(unlock_after_expiry_starts_from_now); RUN(rejects_zero_and_never_switches_on);
    RUN(rejects_oversize_and_never_switches_on); RUN(topup_past_total_cap_is_refused_unchanged);
    RUN(survives_clock_wrap); RUN(expired_session_never_revives);
    RUN(lock_stops_immediately); RUN(remaining_rounds_up);
T_MAIN_END
