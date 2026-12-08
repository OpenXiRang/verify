#include <stdint.h>

#define UART_BASE   0x10000000UL
#define SYSCON_BASE 0x00100000UL
#define GRTC_BASE   0x00101000UL
#define CLINT_BASE  0x02000000UL
#define PLIC_BASE   0x0C000000UL
#define FWCFG_BASE  0x10100000UL
#define VIRTIO_BASE 0x10001000UL

static inline void mmio_w32(uintptr_t addr, uint32_t val) {
    *(volatile uint32_t *)addr = val;
}
static inline uint32_t mmio_r32(uintptr_t addr) {
    return *(volatile uint32_t *)addr;
}
static inline void mmio_w16(uintptr_t addr, uint16_t val) {
    *(volatile uint16_t *)addr = val;
}
static inline uint8_t mmio_r8(uintptr_t addr) {
    return *(volatile uint8_t *)addr;
}
static inline void mmio_w8(uintptr_t addr, uint8_t val) {
    *(volatile uint8_t *)addr = val;
}

static void uart_putc(char c) {
    while ((mmio_r8(UART_BASE + 5) & 0x20) == 0) {}
    mmio_w8(UART_BASE + 0, (uint8_t)c);
}

static void uart_puts(const char *s) {
    while (*s) {
        if (*s == '\n') uart_putc('\r');
        uart_putc(*s++);
    }
}

static void uart_hex(uint32_t v) {
    for (int i = 28; i >= 0; i -= 4) {
        uint32_t d = (v >> i) & 0xF;
        uart_putc((char)(d < 10 ? ('0' + d) : ('a' + d - 10)));
    }
}

static void fail(const char *msg) {
    uart_puts("DRV_FAIL: ");
    uart_puts(msg);
    uart_puts("\n");
    mmio_w32(SYSCON_BASE, 0x00013333U);
    while (1) {}
}

int main(void) {
    uart_puts("OpenXiRang Bare-Metal Driver Suite\n");

    /* 1. CLINT mtime monotonic & MSIP check */
    uint32_t t0 = mmio_r32(CLINT_BASE + 0xBFF8);
    for (volatile int i = 0; i < 2000; i++) {}
    uint32_t t1 = mmio_r32(CLINT_BASE + 0xBFF8);
    if (t1 <= t0) fail("clint mtime not advancing");
    mmio_w32(CLINT_BASE + 0x0000, 1);
    if ((mmio_r32(CLINT_BASE + 0x0000) & 1) != 1) fail("clint msip set failed");
    mmio_w32(CLINT_BASE + 0x0000, 0);
    uart_puts("DRV_CLINT_PASS\n");

    /* 2. PLIC priority & threshold */
    mmio_w32(PLIC_BASE + 10 * 4, 3);
    if ((mmio_r32(PLIC_BASE + 10 * 4) & 7) != 3) fail("plic prio rw failed");
    mmio_w32(PLIC_BASE + 10 * 4, 0);
    uart_puts("DRV_PLIC_PASS\n");

    /* 3. Goldfish RTC 64-bit time latch */
    uint32_t g0 = mmio_r32(GRTC_BASE + 0x00);
    uint32_t g0h = mmio_r32(GRTC_BASE + 0x04);
    (void)g0h;
    for (volatile int i = 0; i < 2000; i++) {}
    uint32_t g1 = mmio_r32(GRTC_BASE + 0x00);
    if (g1 == g0) fail("goldfish-rtc not ticking");
    uart_puts("DRV_GRTC_PASS\n");

    /* 4. QEMU fw_cfg signature "QEMU" (big-endian selector 0x0000 at +0x08, data at +0x00) */
    mmio_w16(FWCFG_BASE + 0x08, 0x0000);
    char sig[5];
    for (int i = 0; i < 4; i++) sig[i] = (char)mmio_r8(FWCFG_BASE + 0x00);
    sig[4] = 0;
    if (sig[0] != 'Q' || sig[1] != 'E' || sig[2] != 'M' || sig[3] != 'U') fail("fwcfg sig mismatch");
    uart_puts("DRV_FWCFG_PASS\n");

    /* 5. VirtIO-MMIO bus scan */
    int vio_slots = 0;
    for (int s = 0; s < 8; s++) {
        uintptr_t base = VIRTIO_BASE + (uintptr_t)s * 0x1000UL;
        uint32_t magic = mmio_r32(base + 0x00);
        uint32_t ver = mmio_r32(base + 0x04);
        if (magic == 0x74726976U && (ver == 1U || ver == 2U)) vio_slots++;
    }
    if (vio_slots != 8) fail("virtio-mmio slots mismatch");
    uart_puts("DRV_VIRTIO_PASS slots=0x");
    uart_hex((uint32_t)vio_slots);
    uart_puts("\n");

    uart_puts("ALL_BARE_DRIVERS_PASS\n");
    /* 6. Syscon clean poweroff */
    mmio_w32(SYSCON_BASE, 0x00005555U);
    return 0;
}
