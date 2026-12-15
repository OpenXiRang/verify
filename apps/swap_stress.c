#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void read_swap_kb(long *total_kb, long *free_kb) {
    FILE *f = fopen("/proc/meminfo", "r");
    assert(f != NULL);
    char line[256];
    *total_kb = -1;
    *free_kb = -1;
    while (fgets(line, sizeof(line), f)) {
        long v = 0;
        if (sscanf(line, "SwapTotal: %ld kB", &v) == 1) *total_kb = v;
        if (sscanf(line, "SwapFree: %ld kB", &v) == 1) *free_kb = v;
    }
    fclose(f);
}

int main(void) {
    long swap_total = 0, swap_free_before = 0, swap_free_after = 0;
    read_swap_kb(&swap_total, &swap_free_before);
    assert(swap_total > 0);

    const size_t nchunks = 160;
    const size_t chunk_sz = 1024 * 1024;
    uint32_t **chunks = calloc(nchunks, sizeof(uint32_t *));
    assert(chunks != NULL);

    for (size_t i = 0; i < nchunks; i++) {
        chunks[i] = malloc(chunk_sz);
        assert(chunks[i] != NULL);
        for (size_t off = 0; off < chunk_sz / sizeof(uint32_t); off += 1024) {
            chunks[i][off] = (uint32_t)(i * 131u + off * 17u + 0xA5A50001u);
        }
    }

    read_swap_kb(&swap_total, &swap_free_after);
    printf("SWAP_MEMINFO total_kb=%ld free_before=%ld free_after=%ld\n",
           swap_total, swap_free_before, swap_free_after);
    assert(swap_free_after < swap_free_before);

    for (size_t i = 0; i < nchunks; i++) {
        for (size_t off = 0; off < chunk_sz / sizeof(uint32_t); off += 1024) {
            uint32_t exp = (uint32_t)(i * 131u + off * 17u + 0xA5A50001u);
            assert(chunks[i][off] == exp);
        }
        free(chunks[i]);
    }
    free(chunks);
    printf("SWAP_PRESSURE_PASS\n");
    return 0;
}
