#include <stdint.h>
#include <stdio.h>
#include <string.h>

static uint32_t rol32(uint32_t v, int n) { return (v << n) | (v >> (32 - n)); }

static void sha1(const uint8_t *msg, size_t len, uint32_t out[5]) {
    uint32_t h0 = 0x67452301u, h1 = 0xefcdab89u, h2 = 0x98badcfeu, h3 = 0x10325476u, h4 = 0xc3d2e1f0u;
    size_t padded_len = ((len + 9 + 63) / 64) * 64;
    uint8_t buf[256];
    memset(buf, 0, padded_len);
    memcpy(buf, msg, len);
    buf[len] = 0x80u;
    uint64_t bit_len = (uint64_t)len * 8ULL;
    for (int i = 0; i < 8; i++)
        buf[padded_len - 1 - i] = (uint8_t)((bit_len >> (i * 8)) & 0xffu);

    for (size_t off = 0; off < padded_len; off += 64) {
        uint32_t w[80];
        for (int i = 0; i < 16; i++) {
            w[i] = ((uint32_t)buf[off + 4*i] << 24) | ((uint32_t)buf[off + 4*i + 1] << 16)
                 | ((uint32_t)buf[off + 4*i + 2] << 8) | (uint32_t)buf[off + 4*i + 3];
        }
        for (int i = 16; i < 80; i++)
            w[i] = rol32(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
        uint32_t a = h0, b = h1, c = h2, d = h3, e = h4;
        for (int i = 0; i < 80; i++) {
            uint32_t f, k;
            if (i < 20)      { f = (b & c) | ((~b) & d); k = 0x5a827999u; }
            else if (i < 40) { f = b ^ c ^ d;            k = 0x6ed9eba1u; }
            else if (i < 60) { f = (b & c) | (b & d) | (c & d); k = 0x8f1bbcdcu; }
            else             { f = b ^ c ^ d;            k = 0xca62c1d6u; }
            uint32_t tmp = rol32(a, 5) + f + e + k + w[i];
            e = d; d = c; c = rol32(b, 30); b = a; a = tmp;
        }
        h0 += a; h1 += b; h2 += c; h3 += d; h4 += e;
    }
    out[0] = h0; out[1] = h1; out[2] = h2; out[3] = h3; out[4] = h4;
}

int main(void) {
    uint32_t d[5];
    sha1((const uint8_t *)"abc", 3, d);
    if (d[0] != 0xa9993e36u || d[1] != 0x4706816au || d[2] != 0xba3e2571u || d[3] != 0x7850c26cu || d[4] != 0x9cd0d89du) {
        printf("sha1 mismatch: %08x %08x %08x %08x %08x\n", d[0], d[1], d[2], d[3], d[4]);
        return 1;
    }
    const char *m2 = "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
    sha1((const uint8_t *)m2, strlen(m2), d);
    if (d[0] != 0x84983e44u || d[1] != 0x1c3bd26eu || d[2] != 0xbaae4aa1u || d[3] != 0xf95129e5u || d[4] != 0xe54670f1u)
        return 1;
    printf("PASS sha digest=%08x%08x%08x%08x%08x\n", d[0], d[1], d[2], d[3], d[4]);
    return 0;
}
