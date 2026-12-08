#include <stdint.h>
#include <stdio.h>
#include <string.h>

static const char *haystack[] = {
    "LoongArch32R and RISC-V OpenXiRang verification harness",
    "Hardware verification with Spike QEMU gem5 NEMU and LightSSS",
    "AXI4-Lite APB4 AHB5 crossbar bridge and cache subsystem",
    "Ethernet RMII MAC descriptor ring DMA and SPI flash XIP",
    "NSCSCC performance benchmarks and Difftest regression suite",
};

static const char *needles[] = {
    "OpenXiRang", "LightSSS", "bridge", "XIP", "Difftest", "MIPS_NOT_HERE"
};

static int str_find(const char *txt, const char *pat) {
    size_t n = strlen(txt), m = strlen(pat);
    if (m == 0 || m > n) return -1;
    for (size_t i = 0; i <= n - m; i++) {
        if (memcmp(txt + i, pat, m) == 0) return (int)i;
    }
    return -1;
}

int main(void) {
    int hits = 0;
    for (size_t j = 0; j < sizeof(needles) / sizeof(needles[0]); j++) {
        for (size_t i = 0; i < sizeof(haystack) / sizeof(haystack[0]); i++) {
            if (str_find(haystack[i], needles[j]) >= 0) hits++;
        }
    }
    if (hits != 5) {
        printf("stringsearch mismatch hits=%d\n", hits);
        return 1;
    }
    printf("PASS stringsearch hits=%d\n", hits);
    return 0;
}
