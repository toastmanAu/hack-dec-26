/* Portable SHA-256 + HMAC-SHA256. Names carry an oc_ prefix because ESP-IDF's
 * wpa_supplicant already exports a different hmac_sha256(). Same source runs on the plug and in host tests,
 * so the tags the tests check are the tags the plug computes. */
#ifndef HMAC_SHA256_H
#define HMAC_SHA256_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

void oc_sha256(const uint8_t *msg, size_t len, uint8_t out[32]);
void oc_hmac_sha256(const uint8_t *key, size_t key_len,
                 const uint8_t *msg, size_t msg_len, uint8_t out[32]);
/* Constant-time compare: 1 if equal. Run time does not depend on where they differ. */
int oc_ct_equal(const uint8_t *a, const uint8_t *b, size_t n);

#ifdef __cplusplus
}
#endif
#endif
