#include <stdint.h>
#include <stdio.h>

#define N 512

int main(void) {
    uint32_t a[N];
    uint32_t s = 0x12345678u;
    uint32_t xor_in = 0;
    for (int i = 0; i < N; i++) {
        s = s * 1664525u + 1013904223u;
        a[i] = s ^ (uint32_t)(i * 17);
        xor_in ^= a[i];
    }
    for (int i = 0; i < N - 1; i++) {
        for (int j = 0; j < N - 1 - i; j++) {
            if (a[j] > a[j + 1]) {
                uint32_t t = a[j]; a[j] = a[j + 1]; a[j + 1] = t;
            }
        }
    }
    uint32_t xor_out = a[0];
    for (int i = 1; i < N; i++) {
        if (a[i - 1] > a[i]) return 1;
        xor_out ^= a[i];
    }
    if (xor_in != xor_out) return 1;
    printf("PASS bubble_sort min=%u max=%u xor=0x%08x\n", a[0], a[N - 1], xor_out);
    return 0;
}
