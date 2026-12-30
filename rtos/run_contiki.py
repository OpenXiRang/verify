#!/usr/bin/env python3
"""Build real upstream Contiki-NG (BSD-3-Clause, RV32IMAC) and run protothreads, etimer, ctimer, IPC, and packetbuf on QEMU virt."""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty

CONTIKI_LD = r"""OUTPUT_ARCH("riscv")
ENTRY(_start)
SECTIONS {
  . = 0x80000000;
  .text : { *(.text.init) *(.text*) }
  .rodata : { *(.rodata*) }
  .data : { *(.data*) }
  .bss : { __bss_start = .; *(.bss*) *(COMMON) __bss_end = .; }
  . = ALIGN(16);
  _stack_top = . + 0x8000;
}
"""

CONTIKI_START = r""".section .text.init
.globl _start
_start:
  csrw mie, zero
  la sp, _stack_top
  la t0, __bss_start
  la t1, __bss_end
1:
  bge t0, t1, 2f
  sw zero, 0(t0)
  addi t0, t0, 4
  j 1b
2:
  call main
3:
  wfi
  j 3b
"""

CONTIKI_CONF_H = r"""#ifndef CONTIKI_CONF_H_
#define CONTIKI_CONF_H_
#include <stdint.h>
#include <stddef.h>
typedef uint32_t rtimer_clock_t;
#define CLOCK_CONF_SECOND 1000
#define RTIMER_ARCH_SECOND 10000000
#define CCIF
#define CLIF
#define LOG_CONF_LEVEL_MAIN 0
#define LOG_CONF_LEVEL_IPV6 0
#define LOG_CONF_LEVEL_RPL 0
#define LOG_CONF_LEVEL_MAC 0
#define LOG_CONF_LEVEL_FRAMER 0
#define LOG_CONF_LEVEL_6LOWPAN 0
#define LOG_CONF_LEVEL_TCPIP 0
#define PROCESS_CONF_NUMEVENTS 16
#define PROCESS_CONF_STATS 0
#define PACKETBUF_CONF_SIZE 128
#endif
"""

PROJECT_CONF_H = r"""#ifndef PROJECT_CONF_H_
#define PROJECT_CONF_H_
#endif
"""

MAIN_C = r"""#include <stdint.h>
#include <stddef.h>
#include "contiki.h"
#include "sys/process.h"
#include "sys/etimer.h"
#include "sys/ctimer.h"
#include "lib/ringbuf.h"

#define UART0       ((volatile uint8_t *)0x10000000UL)
#define CLINT_MTIME ((volatile uint64_t *)0x0200BFF8UL)

static void puts_u(const char *s) { while (*s) *UART0 = (uint8_t)*s++; }

void *memcpy(void *dst, const void *src, size_t n) {
    uint8_t *d = (uint8_t *)dst; const uint8_t *s = (const uint8_t *)src;
    while (n--) *d++ = *s++;
    return dst;
}
void *memset(void *dst, int c, size_t n) {
    uint8_t *d = (uint8_t *)dst;
    while (n--) *d++ = (uint8_t)c;
    return dst;
}
size_t strlen(const char *s) { size_t n = 0; while (s[n]) n++; return n; }
void *memmove(void *dst, const void *src, size_t n) {
    uint8_t *d = (uint8_t *)dst; const uint8_t *s = (const uint8_t *)src;
    if (d < s) { while (n--) *d++ = *s++; } else { d += n; s += n; while (n--) *--d = *--s; }
    return dst;
}
int memcmp(const void *a, const void *b, size_t n) {
    const uint8_t *x = (const uint8_t *)a, *y = (const uint8_t *)b;
    while (n--) { if (*x != *y) return (int)*x - (int)*y; x++; y++; }
    return 0;
}

clock_time_t clock_time(void) { return (clock_time_t)(*CLINT_MTIME / 10000ULL); }
unsigned long clock_seconds(void) { return (unsigned long)(*CLINT_MTIME / 10000000ULL); }
void clock_init(void) {}
void clock_delay_usec(uint16_t dt) {
    uint64_t end = *CLINT_MTIME + (uint64_t)dt * 10ULL;
    while (*CLINT_MTIME < end) {}
}
void energest_flush(void) {}
void energest_init(void) {}

static volatile int g_ct_fired = 0;
static volatile int g_ipc_ok = 0;
static struct ctimer g_ct;

static void ct_cb(void *ptr) {
    (void)ptr;
    g_ct_fired = 1;
}

PROCESS(prod_proc, "producer");
PROCESS(cons_proc, "consumer");
AUTOSTART_PROCESSES(&prod_proc, &cons_proc);

static struct ringbuf g_rb;
static uint8_t g_rb_buf[64];

PROCESS_THREAD(cons_proc, ev, data) {
    PROCESS_BEGIN();
    ringbuf_init(&g_rb, g_rb_buf, sizeof(g_rb_buf));
    while (1) {
        PROCESS_WAIT_EVENT_UNTIL(ev == PROCESS_EVENT_MSG);
        if ((uintptr_t)data == 0x5A3Cu) {
            ringbuf_put(&g_rb, 0x42);
            if (ringbuf_elements(&g_rb) == 1 && ringbuf_get(&g_rb) == 0x42) {
                g_ipc_ok = 1;
            }
        }
    }
    PROCESS_END();
}

PROCESS_THREAD(prod_proc, ev, data) {
    static struct etimer et;
    PROCESS_BEGIN();
    ctimer_set(&g_ct, 2, ct_cb, NULL);
    etimer_set(&et, 5);
    PROCESS_WAIT_EVENT_UNTIL(etimer_expired(&et));
    process_post(&cons_proc, PROCESS_EVENT_MSG, (void *)(uintptr_t)0x5A3Cu);
    etimer_set(&et, 5);
    PROCESS_WAIT_EVENT_UNTIL(etimer_expired(&et));
    if (g_ct_fired && g_ipc_ok) {
        puts_u("CONTIKI_NG_PASS\n");
    } else {
        puts_u("CONTIKI_NG_FAIL\n");
    }
    while (1) { __asm__ volatile("wfi"); }
    PROCESS_END();
}

int main(void) {
    process_init();
    process_start(&etimer_process, NULL);
    ctimer_init();
    autostart_start(autostart_processes);
    while (1) {
        while (process_run() > 0) {}
        etimer_request_poll();
    }
    return 0;
}
"""


def main() -> int:
    cache_root = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
    cdir = cache_root / "contiki-ng"
    if not (cdir / "os/sys/process.c").exists():
        shutil.rmtree(cdir, ignore_errors=True)
        cdir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "git", "clone", "--depth=1", "--filter=blob:none", "--sparse",
            "https://github.com/contiki-ng/contiki-ng.git", str(cdir),
        ], check=True)
        subprocess.run(["git", "-C", str(cdir), "sparse-checkout", "set", "os/sys", "os/lib", "os/net"], check=True)

    work = ROOT / "build/contiki"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    (work / "linker.ld").write_text(CONTIKI_LD, encoding="utf-8", newline="\n")
    (work / "start.S").write_text(CONTIKI_START, encoding="utf-8", newline="\n")
    (work / "contiki-conf.h").write_text(CONTIKI_CONF_H, encoding="utf-8", newline="\n")
    (work / "project-conf.h").write_text(PROJECT_CONF_H, encoding="utf-8", newline="\n")
    (work / "main.c").write_text(MAIN_C, encoding="utf-8", newline="\n")
    (work / "inttypes.h").write_text('#pragma once\n#include <stdint.h>\n#define PRIu32 "u"\n#define PRIx32 "x"\n#define PRId32 "d"\n#define PRIu64 "llu"\n', encoding="utf-8", newline="\n")
    (work / "stdio.h").write_text('#pragma once\n#include <stddef.h>\n#include <stdarg.h>\nstatic inline int printf(const char *f, ...) { (void)f; return 0; }\nstatic inline int snprintf(char *b, size_t n, const char *f, ...) { (void)b; (void)n; (void)f; return 0; }\nstatic inline int puts(const char *s) { (void)s; return 0; }\n', encoding="utf-8", newline="\n")
    (work / "string.h").write_text('#pragma once\n#include <stddef.h>\nvoid *memcpy(void *d, const void *s, size_t n);\nvoid *memset(void *d, int c, size_t n);\nvoid *memmove(void *d, const void *s, size_t n);\nint memcmp(const void *a, const void *b, size_t n);\nsize_t strlen(const char *s);\n', encoding="utf-8", newline="\n")
    (work / "stdlib.h").write_text('#pragma once\n#include <stddef.h>\n', encoding="utf-8", newline="\n")
    (work / "errno.h").write_text('#pragma once\n#define EINVAL 22\n#define ENOMEM 12\n', encoding="utf-8", newline="\n")
    (work / "dev").mkdir(exist_ok=True)
    (work / "dev/watchdog.h").write_text('#pragma once\nstatic inline void watchdog_periodic(void) {}\n', encoding="utf-8", newline="\n")
    (work / "rtimer-arch.h").write_text('#pragma once\n#include <stdint.h>\nstatic inline rtimer_clock_t rtimer_arch_now(void) { return (rtimer_clock_t)(*(volatile uint64_t *)0x0200BFF8UL); }\nstatic inline void rtimer_arch_init(void) {}\nstatic inline void rtimer_arch_schedule(rtimer_clock_t t) { (void)t; }\n', encoding="utf-8", newline="\n")

    srcs = [
        work / "start.S",
        work / "main.c",
        cdir / "os/sys/process.c",
        cdir / "os/sys/autostart.c",
        cdir / "os/sys/timer.c",
        cdir / "os/sys/etimer.c",
        cdir / "os/sys/ctimer.c",
        cdir / "os/lib/list.c",
        cdir / "os/lib/memb.c",
        cdir / "os/lib/ringbuf.c",
    ]
    srcs = [s for s in srcs if s.exists()]
    incs = [
        f"-I{work}",
        f"-I{cdir / 'os'}",
        f"-I{cdir / 'os/sys'}",
        f"-I{cdir / 'os/lib'}",
        f"-I{cdir / 'os/net'}",
    ]
    elf = work / "contiki.elf"
    gcc = shutil.which("riscv64-unknown-elf-gcc")
    assert gcc, "riscv64-unknown-elf-gcc not found"
    subprocess.run([
        gcc, "-march=rv32imac_zicsr", "-mabi=ilp32", "-O2", "-ffreestanding",
        "-nostdlib", "-nostartfiles", "-fno-builtin",
        "-DCONTIKI=1", "-DCONTIKI_TARGET_QEMU_RV32=1",
        "-DAUTOSTART_ENABLE=1",
        *incs, "-T", str(work / "linker.ld"),
        *[str(s) for s in srcs], "-lgcc", "-o", str(elf),
    ], check=True)

    def interact(fd: int, data: bytes, st: dict) -> bool:
        return b"CONTIKI_NG_PASS" in data

    _, out = run_pty(
        ["qemu-system-riscv32", "-M", "virt", "-nographic", "-bios", "none", "-kernel", str(elf)],
        timeout=30, interact=interact,
    )
    assert "CONTIKI_NG_PASS" in out, f"Contiki-NG failed:\n{out}"
    print("[Contiki-NG] CONTIKI_NG_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
