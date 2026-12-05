/* Tiny host test harness: CHECK() records failures, each test is a function. */
#ifndef T_H
#define T_H
#include <stdio.h>
#include <string.h>
#include <stdint.h>

extern int t_fails, t_checks;
#define CHECK(c) do { t_checks++; if (!(c)) { t_fails++; \
    printf("  FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)
#define CHECK_EQ(a, b) do { t_checks++; long long _a = (long long)(a), _b = (long long)(b); \
    if (_a != _b) { t_fails++; printf("  FAIL %s:%d: %s == %s (%lld vs %lld)\n", \
    __FILE__, __LINE__, #a, #b, _a, _b); } } while (0)
#define RUN(fn) do { int _before = t_fails; fn(); \
    printf("%s %s\n", t_fails == _before ? "ok  " : "FAIL", #fn); } while (0)
#define T_MAIN_BEGIN int t_fails, t_checks; int main(void) {
#define T_MAIN_END printf("%d checks, %d failed\n", t_checks, t_fails); return t_fails ? 1 : 0; }

static inline int unhex(const char *s, uint8_t *out) {
    int n = 0;
    for (; s[0] && s[1]; s += 2) { unsigned v; sscanf(s, "%2x", &v); out[n++] = (uint8_t)v; }
    return n;
}
#endif
