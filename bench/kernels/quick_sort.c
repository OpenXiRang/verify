#include <stdint.h>
#include <stdio.h>

#define N 4096

static void qsort_u32(uint32_t *a, int lo, int hi) {
    if (lo >= hi) return;
    uint32_t pivot = a[lo + (hi - lo) / 2];
    int i = lo, j = hi;
    while (i <= j) {
        while (a[i] < pivot) i++;
        while (a[j] > pivot) j--;
        if (i <= j) {
            uint32_t t = a[i]; a[i] = a[j]; a[j] = t;
            i++; j--;
        }
    }
    if (lo < j) qsort_u32(a, lo, j);
    if (i < hi) qsort_u32(a, i, hi);
}

int main(void) {
    static uint32_t a[N];
    uint32_t s = 0xdeadc0deu, xor_in = 0;
    for (int i = 0; i < N; i++) {
        s = s * 1664525u + 1013904223u;
        a[i] = s;
        xor_in ^= s;
    }
    qsort_u32(a, 0, N - 1);
    uint32_t xor_out = a[0];
    for (int i = 1; i < N; i++) {
        if (a[i - 1] > a[i]) return 1;
        xor_out ^= a[i];
    }
    if (xor_in != xor_out) return 1;
    printf("PASS quick_sort n=%d xor=0x%08x\n", N, xor_out);
    return 0;
}
