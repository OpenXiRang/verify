#include <stdint.h>
#include <stdio.h>

#define N 512

int main(void) {
    uint32_t a[N];
    uint32_t s = 0xfaceb00cu, xor_in = 0;
    for (int i = 0; i < N; i++) {
        s = s * 1664525u + 1013904223u;
        a[i] = s ^ (uint32_t)(i * 31);
        xor_in ^= a[i];
    }
    for (int i = 0; i < N - 1; i++) {
        int m = i;
        for (int j = i + 1; j < N; j++) {
            if (a[j] < a[m]) m = j;
        }
        uint32_t t = a[i]; a[i] = a[m]; a[m] = t;
    }
    uint32_t xor_out = a[0];
    for (int i = 1; i < N; i++) {
        if (a[i - 1] > a[i]) return 1;
        xor_out ^= a[i];
    }
    if (xor_in != xor_out) return 1;
    printf("PASS select_sort n=%d xor=0x%08x\n", N, xor_out);
    return 0;
}
