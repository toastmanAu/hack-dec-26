/* Paid-time timer for one plug (design §4). The plug owns the deadline (D1):
 * nothing but an expiry or an authenticated lock() ever turns the output off.
 * Pure logic: the caller passes the clock in, so the same code runs in host tests. */
#ifndef OUTLET_TIMER_H
#define OUTLET_TIMER_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

#define OT_MAX_UNLOCK_S 14400u   /* 4 h per unlock */
#define OT_MAX_TOTAL_S  28800u   /* 8 h total remaining */

enum { OT_OK = 0, OT_ZERO = 1, OT_TOO_LONG = 2, OT_OVER_TOTAL = 3 };

typedef struct {
    uint64_t start_us;   /* clock value when the current session began */
    uint64_t dur_us;     /* total length of the session; 0 = no session */
} outlet_timer;

void     ot_init(outlet_timer *t);
/* Add `seconds` of paid time. Returns an OT_* code; on any refusal nothing changes. */
int      ot_unlock(outlet_timer *t, uint64_t now_us, uint32_t seconds);
void     ot_lock(outlet_timer *t);
/* Call every loop. Clears a finished session. Returns 1 if the output must be ON. */
int      ot_tick(outlet_timer *t, uint64_t now_us);
/* Whole seconds left, rounded up (0 only when nothing is left). */
uint32_t ot_remaining_s(const outlet_timer *t, uint64_t now_us);

#ifdef __cplusplus
}
#endif
#endif
