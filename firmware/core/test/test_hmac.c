#include "t.h"
#include "../hmac_sha256.h"

static void hexeq(const uint8_t *got, const char *want_hex, int n) {
    uint8_t want[64]; unhex(want_hex, want);
    CHECK(memcmp(got, want, (size_t)n) == 0);
}

static void sha256_empty(void) {
    uint8_t d[32]; oc_sha256((const uint8_t *)"", 0, d);
    hexeq(d, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", 32);
}
static void sha256_abc(void) {
    uint8_t d[32]; oc_sha256((const uint8_t *)"abc", 3, d);
    hexeq(d, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", 32);
}
static void sha256_multiblock(void) {            /* 1000 bytes: crosses many 64-byte blocks */
    uint8_t m[1000], d[32]; memset(m, 'a', sizeof m); oc_sha256(m, sizeof m, d);
    hexeq(d, "41edece42d63e8d9bf515a9ba6932e1c20cbc9f5a5d134645adb5db1b9737ea3", 32);
}
static void hmac_rfc4231_case1(void) {
    uint8_t k[20], d[32]; memset(k, 0x0b, sizeof k);
    oc_hmac_sha256(k, sizeof k, (const uint8_t *)"Hi There", 8, d);
    hexeq(d, "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7", 32);
}
static void hmac_key_longer_than_block(void) {   /* RFC 4231 case 6: key is hashed first */
    uint8_t k[131], d[32]; memset(k, 0xaa, sizeof k);
    const char *m = "Test Using Larger Than Block-Size Key - Hash Key First";
    oc_hmac_sha256(k, sizeof k, (const uint8_t *)m, strlen(m), d);
    hexeq(d, "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54", 32);
}
static void ct_equal_compares_all_bytes(void) {
    uint8_t a[16], b[16]; memset(a, 7, 16); memset(b, 7, 16);
    CHECK(oc_ct_equal(a, b, 16));
    b[15] ^= 1; CHECK(!oc_ct_equal(a, b, 16));      /* last byte */
    b[15] ^= 1; b[0] ^= 0x80; CHECK(!oc_ct_equal(a, b, 16)); /* first byte */
}

T_MAIN_BEGIN
    RUN(sha256_empty); RUN(sha256_abc); RUN(sha256_multiblock);
    RUN(hmac_rfc4231_case1); RUN(hmac_key_longer_than_block);
    RUN(ct_equal_compares_all_bytes);
T_MAIN_END
