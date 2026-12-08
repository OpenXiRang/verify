#include <stdint.h>
#include <stdio.h>

#define N 16384

int main(void) {
    static uint32_t a[N], b[N], c[N];
    for (int i = 0; i < N; i++) {
        a[i] = (uint32_t)(i * 3 + 1);
        b[i] = (uint32_t)(i * 5 + 2);
        c[i] = 0;
    }
    for (int i = 0; i < N; i++) c[i] = a[i];
    for (int i = 0; i < N; i++) b[i] = 3u * c[i];
    for (int i = 0; i < N; i++) c[i] = a[i] + b[i];
    for (int i = 0; i < N; i++) a[i] = b[i] + 2u * c[i];
    for (int i = 0; i < N; i++) {
        uint32_t expected_c = (uint32_t)(i * 3 + 1) * 4u;
        uint32_t expected_b = (uint32_t)(i * 3 + 1) * 3u;
        uint32_t expected_a = expected_b + 2u * expected_c;
        if (a[i] != expected_a || b[i] != expected_b || c[i] != expected_c)
            return 1;
    }
    printf("PASS stream_copy n=%d a_last=%u\n", N, a[N - 1]);
    return 0;
}
