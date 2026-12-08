#include <stdint.h>
#include <stdio.h>
#include <string.h>

static uint32_t crc32_ieee(const uint8_t *buf, size_t len) {
    uint32_t crc = 0xffffffffu;
    for (size_t i = 0; i < len; i++) {
        crc ^= buf[i];
        for (int b = 0; b < 8; b++)
            crc = (crc & 1u) ? ((crc >> 1) ^ 0xedb88320u) : (crc >> 1);
    }
    return ~crc;
}

int main(void) {
    const uint8_t vec[] = "123456789";
    uint32_t c1 = crc32_ieee(vec, 9);
    if (c1 != 0xcbf43926u) {
        printf("crc32 vector fail: 0x%08x\n", c1);
        return 1;
    }
    uint8_t blk[4096];
    for (size_t i = 0; i < sizeof(blk); i++) blk[i] = (uint8_t)((i * 131u + 7u) & 0xffu);
    uint32_t c2 = crc32_ieee(blk, sizeof(blk));
    printf("PASS crc32 vec=0x%08x blk=0x%08x\n", c1, c2);
    return 0;
}
