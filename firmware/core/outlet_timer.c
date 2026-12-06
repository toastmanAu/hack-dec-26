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
    if (seconds == 0) return OT_ZERO;
    if (seconds > OT_MAX_UNLOCK_S) return OT_TOO_LONG;
    /* Time already used is gone: only what is still left counts against the total. */
    uint64_t left = t->dur_us ? remaining_us(t, now_us) : 0;
    uint64_t add = (uint64_t)seconds * US_PER_S;
    if (left + add > (uint64_t)OT_MAX_TOTAL_S * US_PER_S) return OT_OVER_TOTAL;
    if (left == 0) {            /* idle or expired: start a fresh session */
        t->start_us = now_us;
        t->dur_us = add;
    } else {
        t->dur_us += add;       /* top-up: extend the running session */
    }
    return OT_OK;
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
