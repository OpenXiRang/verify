#include <stdint.h>

#define UART_BASE   0x10000000UL
#define SYSCON_BASE 0x00100000UL
#define GRTC_BASE   0x00101000UL
#define CLINT_BASE  0x02000000UL
#define PLIC_BASE   0x0C000000UL
#define FWCFG_BASE  0x10100000UL
#define VIRTIO_BASE 0x10001000UL

extern void _trap_vec(void);
static volatile uint32_t g_irq_seen = 0;
static volatile uint8_t  g_irq_ch = 0;
static volatile uint64_t g_irq_mcause = 0;

static inline void mmio_w32(uintptr_t addr, uint32_t val) { *(volatile uint32_t *)addr = val; }
static inline uint32_t mmio_r32(uintptr_t addr) { return *(volatile uint32_t *)addr; }
static inline void mmio_w16(uintptr_t addr, uint16_t val) { *(volatile uint16_t *)addr = val; }
static inline uint8_t mmio_r8(uintptr_t addr) { return *(volatile uint8_t *)addr; }
static inline void mmio_w8(uintptr_t addr, uint8_t val) { *(volatile uint8_t *)addr = val; }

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
    uart_puts("DRV_FAIL: "); uart_puts(msg); uart_puts("\n");
    mmio_w32(SYSCON_BASE, 0x00013333U);
    while (1) {}
}

void bare_trap_handler(uint64_t mcause) {
    g_irq_mcause = mcause;
    uint32_t irq = mmio_r32(PLIC_BASE + 0x200004UL);
    if (irq == 10U) {
        g_irq_ch = mmio_r8(UART_BASE + 0);
        g_irq_seen = 1U;
        mmio_w8(UART_BASE + 1, 0x00);
        mmio_w32(PLIC_BASE + 0x200004UL, irq);
    }
}

int main(void) {
    uart_puts("OpenXiRang Bare-Metal Driver Suite\n");

    /* 1. CLINT mtime & MSIP */
    uint32_t t0 = mmio_r32(CLINT_BASE + 0xBFF8);
    for (volatile int i = 0; i < 2000; i++) {}
    uint32_t t1 = mmio_r32(CLINT_BASE + 0xBFF8);
    if (t1 <= t0) fail("clint mtime not advancing");
    mmio_w32(CLINT_BASE + 0x0000, 1);
    if ((mmio_r32(CLINT_BASE + 0x0000) & 1) != 1) fail("clint msip set failed");
    mmio_w32(CLINT_BASE + 0x0000, 0);
    uart_puts("DRV_CLINT_PASS\n");

    /* 2. PLIC priority & real UART0 IRQ 10 loopback interrupt */
    mmio_w32(PLIC_BASE + 10 * 4, 3);
    if ((mmio_r32(PLIC_BASE + 10 * 4) & 7) != 3) fail("plic prio rw failed");
    uart_puts("DRV_PLIC_PASS\n");

    __asm__ volatile("csrw mtvec, %0" :: "r"((uintptr_t)_trap_vec));
    mmio_w32(PLIC_BASE + 0x002000UL, (1U << 10)); /* enable IRQ 10 for ctx 0 (M-mode) */
    mmio_w32(PLIC_BASE + 0x200000UL, 0U);          /* threshold 0 */
    __asm__ volatile("csrs mie, %0" :: "r"(1UL << 11));
    __asm__ volatile("csrs mstatus, %0" :: "r"(1UL << 3));
    mmio_w8(UART_BASE + 4, 0x10); /* MCR loopback */
    mmio_w8(UART_BASE + 1, 0x01); /* IER RX data available */
    mmio_w8(UART_BASE + 0, 0x5A); /* THR loopback TX */
    for (volatile int i = 0; i < 200000 && !g_irq_seen; i++) {}
    __asm__ volatile("csrc mstatus, %0" :: "r"(1UL << 3));
    mmio_w8(UART_BASE + 1, 0x00);
    mmio_w8(UART_BASE + 4, 0x00);
    mmio_w32(PLIC_BASE + 0x002000UL, 0U);
    mmio_w32(PLIC_BASE + 10 * 4, 0U);
    if (!g_irq_seen || g_irq_ch != 0x5A || g_irq_mcause != 0x800000000000000bULL)
        fail("plic uart irq loopback failed");
    uart_puts("DRV_PLIC_UART_IRQ_PASS\n");

    /* 3. Goldfish RTC */
    uint32_t g0 = mmio_r32(GRTC_BASE + 0x00);
    (void)mmio_r32(GRTC_BASE + 0x04);
    for (volatile int i = 0; i < 2000; i++) {}
    if (mmio_r32(GRTC_BASE + 0x00) == g0) fail("goldfish-rtc not ticking");
    uart_puts("DRV_GRTC_PASS\n");

    /* 4. fw_cfg */
    mmio_w16(FWCFG_BASE + 0x08, 0x0000);
    char sig[5];
    for (int i = 0; i < 4; i++) sig[i] = (char)mmio_r8(FWCFG_BASE + 0x00);
    sig[4] = 0;
    if (sig[0] != 'Q' || sig[1] != 'E' || sig[2] != 'M' || sig[3] != 'U') fail("fwcfg sig mismatch");
    uart_puts("DRV_FWCFG_PASS\n");

    /* 5. VirtIO-MMIO scan + real virtio-rng status/feature handshake */
    int vio_slots = 0;
    int rng_ok = 0;
    for (int s = 0; s < 8; s++) {
        uintptr_t base = VIRTIO_BASE + (uintptr_t)s * 0x1000UL;
        uint32_t magic = mmio_r32(base + 0x00);
        uint32_t ver = mmio_r32(base + 0x04);
        uint32_t dev_id = mmio_r32(base + 0x08);
        if (magic == 0x74726976U && (ver == 1U || ver == 2U)) vio_slots++;
        if (magic == 0x74726976U && dev_id == 4U) {
            mmio_w32(base + 0x70, 0U);
            mmio_w32(base + 0x70, 1U | 2U);      /* ACKNOWLEDGE | DRIVER */
            mmio_w32(base + 0x70, 1U | 2U | 8U); /* FEATURES_OK */
            uint32_t st = mmio_r32(base + 0x70);
            mmio_w32(base + 0x70, 0U);
            if ((st & 8U) != 0U) rng_ok = 1;
        }
    }
    if (vio_slots != 8) fail("virtio-mmio slots mismatch");
    uart_puts("DRV_VIRTIO_PASS slots=0x"); uart_hex((uint32_t)vio_slots); uart_puts("\n");
    if (!rng_ok) fail("virtio-rng handshake failed");
    uart_puts("DRV_VIRTIO_HANDSHAKE_PASS\n");

    uart_puts("ALL_BARE_DRIVERS_PASS\n");
    mmio_w32(SYSCON_BASE, 0x00005555U);
    return 0;
}
