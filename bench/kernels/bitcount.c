#include <stdint.h>
#include <stdio.h>

static int bc_naive(uint32_t x) {
    int n = 0;
    while (x) { n += (x & 1u); x >>= 1; }
    return n;
}

static int bc_kernighan(uint32_t x) {
    int n = 0;
    for (; x; n++) x &= (x - 1u);
    return n;
}

static int bc_swar(uint32_t x) {
    x = x - ((x >> 1) & 0x55555555u);
    x = (x & 0x33333333u) + ((x >> 2) & 0x33333333u);
    x = (x + (x >> 4)) & 0x0f0f0f0fu;
    return (int)((x * 0x01010101u) >> 24);
}

static uint8_t lut4[16] = {0,1,1,2,1,2,2,3,1,2,2,3,2,3,3,4};
static int bc_lut(uint32_t x) {
    int n = 0;
    for (int i = 0; i < 8; i++) { n += lut4[x & 0xfu]; x >>= 4; }
    return n;
}

int main(void) {
    uint64_t total = 0;
    for (uint32_t i = 0; i < 50000u; i++) {
        uint32_t v = i * 2654435761u ^ (i >> 3);
        int a = bc_naive(v), b = bc_kernighan(v), c = bc_swar(v), d = bc_lut(v);
        if (a != b || a != c || a != d) {
            printf("bitcount mismatch at %u: %d %d %d %d\n", i, a, b, c, d);
            return 1;
        }
        total += (uint64_t)a;
    }
    if (bc_swar(0xdeadbeefu) != 24 || bc_swar(0xffffffffu) != 32 || bc_swar(0u) != 0)
        return 1;
    printf("PASS bitcount total=%llu\n", (unsigned long long)total);
    return 0;
}
