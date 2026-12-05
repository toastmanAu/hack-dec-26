#include "outlet_timer.h"

#define US_PER_S 1000000ull

/* Microseconds left in the session. Uses unsigned subtraction on purpose:
 * (now - start) is the elapsed time even if the clock has wrapped past zero. */
static uint64_t remaining_us(const outlet_timer *t, uint64_t now_us) {
    uint64_t elapsed = now_us - t->start_us;
    return elapsed < t->dur_us ? t->dur_us - elapsed : 0;
}

void ot_init(outlet_timer *t) { t->start_us = 0; t->dur_us = 0; }

int ot_unlock(outlet_timer *t, uint64_t now_us, uint32_t seconds) {
    /* TODO(Phill): the paid-time rule (design §4 "Timer rules"). About 8 lines.
     *
     * Return OT_ZERO / OT_TOO_LONG / OT_OVER_TOTAL without changing *t, or
     * add the time and return OT_OK.
     *
     * You have: remaining_us(t, now_us), US_PER_S, OT_MAX_UNLOCK_S, OT_MAX_TOTAL_S.
     * State:    t->start_us (when the session began), t->dur_us (its length; 0 = none).
     */
    (void)t; (void)now_us; (void)seconds;
    return 255;
}

void ot_lock(outlet_timer *t) { t->dur_us = 0; }

int ot_tick(outlet_timer *t, uint64_t now_us) {
    if (t->dur_us == 0) return 0;
    if (remaining_us(t, now_us) == 0) { t->dur_us = 0; return 0; }   /* clear: never revive */
    return 1;
}

uint32_t ot_remaining_s(const outlet_timer *t, uint64_t now_us) {
    if (t->dur_us == 0) return 0;
    return (uint32_t)((remaining_us(t, now_us) + US_PER_S - 1) / US_PER_S);
}
