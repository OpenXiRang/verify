#define _POSIX_C_SOURCE 199309L
#include <stdint.h>
#include <time.h>
#include "confreg_time.h"

__attribute__((weak)) unsigned long UART_BASE = 0xbfe001e0UL;
__attribute__((weak)) unsigned long CONFREG_UART_BASE = 0xbfafff10UL;
__attribute__((weak)) unsigned long CONFREG_TIMER_BASE = 0xbfafe000UL;
__attribute__((weak)) unsigned long CONFREG_CLOCKS_PER_SEC = 100000000UL;
__attribute__((weak)) unsigned long CORE_CLOCKS_PER_SEC = 33000000UL;

static uint64_t monotonic_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

unsigned long get_ns(void) {
    return (unsigned long)monotonic_ns();
}

unsigned long get_us(void) {
    return (unsigned long)(monotonic_ns() / 1000ULL);
}

unsigned long get_cpu_clock_count(void) {
    return (unsigned long)((monotonic_ns() * CORE_CLOCKS_PER_SEC) / 1000000000ULL);
}

unsigned long get_confreg_clock_count(void) {
    return (unsigned long)((monotonic_ns() * CONFREG_CLOCKS_PER_SEC) / 1000000000ULL);
}

unsigned long get_clock_count(void) {
#ifdef USE_CPU_CLOCK_COUNT
    return get_cpu_clock_count();
#else
    return get_confreg_clock_count();
#endif
}
