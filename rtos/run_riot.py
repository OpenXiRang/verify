#!/usr/bin/env python3
"""Build real upstream RIOT-OS (LGPL-2.1, RV32IMAC) and run preemptive thread/msg/mutex/CLINT tick test on QEMU virt."""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty

RIOT_LD = r"""OUTPUT_ARCH("riscv")
ENTRY(_start)
SECTIONS {
  . = 0x80000000;
  .text : { *(.init) *(.text*) }
  .rodata : { *(.rodata*) }
  . = ALIGN(16);
  _data_lma = .;
  .data : {
    _data = .;
    *(.data*)
    *(.sdata*)
    _edata = .;
  }
  __global_pointer$ = . + 0x800;
  .bss : { __bss_start = .; *(.bss*) *(.sbss*) *(COMMON) __bss_end = .; }
  . = ALIGN(16);
  _sheap = .;
  _eheap = . + 0x10000;
  _sp = _eheap + 0x8000;
  _isr_stack = _sp;
}
"""

CPU_H = r"""#ifndef CPU_H
#define CPU_H
#include <stdint.h>
#include "cpu_common.h"
#include "cpu_conf_common.h"
#include "architecture.h"
#include "vendor/riscv_csr.h"
#define CLOCK_CORECLOCK 10000000UL
#define CLINT_BASE_ADDR 0x02000000UL
static inline void cpu_init(void);
static inline void board_init(void);
#endif
"""

CPU_CONF_H = r"""#ifndef CPU_CONF_H
#define CPU_CONF_H
#include "cpu_conf_common.h"
#define THREAD_EXTRA_STACKSIZE_PRINTF 0
#define THREAD_STACKSIZE_DEFAULT 2048
#define THREAD_STACKSIZE_IDLE 1024
#define THREAD_STACKSIZE_MAIN 2048
#define ISR_STACKSIZE 2048
#define CONFIG_PRINT_VERBOSE_TRAP_INFO 0
#endif
"""

MAIN_C = r"""#include <stdint.h>
#include <stddef.h>
#include "thread.h"
#include "msg.h"
#include "mutex.h"
#include "irq.h"
#include "irq_arch.h"
#include "sched.h"
#include "vendor/riscv_csr.h"

#define UART0       ((volatile uint8_t *)0x10000000UL)
#define CLINT_MTIME ((volatile uint64_t *)0x0200BFF8UL)
#define CLINT_CMP   ((volatile uint64_t *)0x02004000UL)
#define TICK_CYCLES 10000ULL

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
void __libc_init_array(void) {}
void cpu_init(void) {}
void board_init(void) {}
void sched_arch_idle(void) { __asm__ volatile("wfi"); }
void _assert_panic(void) {
    puts_u("RIOT_ASSERT\n");
    while (1) { __asm__ volatile("wfi"); }
}
void core_panic(int crash_code, const char *message) {
    (void)crash_code;
    puts_u("RIOT_PANIC: ");
    if (message) puts_u(message);
    uint32_t mc = 0, ep = 0, tv = 0;
    __asm__ volatile("csrr %0, mcause; csrr %1, mepc; csrr %2, mtval" : "=r"(mc), "=r"(ep), "=r"(tv));
    const char *hex = "0123456789abcdef";
    puts_u(" mc=0x"); for (int i = 28; i >= 0; i -= 4) *UART0 = hex[(mc >> i) & 0xf];
    puts_u(" ep=0x"); for (int i = 28; i >= 0; i -= 4) *UART0 = hex[(ep >> i) & 0xf];
    puts_u(" tv=0x"); for (int i = 28; i >= 0; i -= 4) *UART0 = hex[(tv >> i) & 0xf];
    puts_u("\n");
    while (1) { __asm__ volatile("wfi"); }
}
void pm_set_lowest(void) { __asm__ volatile("wfi"); }
void pm_off(void) { while (1) { __asm__ volatile("wfi"); } }
void plic_init(void) {}
void plic_isr_handler(void) {}
void clic_init(void) {}
void clic_isr_handler(void) {}
void xh3irq_isr_handler(void) {}
void cpu_jump_to_user(void *func) { (void)func; }
void __assert_func(const char *f, int l, const char *fn, const char *e) {
    (void)f; (void)l; (void)fn; (void)e;
    core_panic(1, "assert");
}

static volatile uint32_t g_ticks = 0;
static volatile uint32_t g_shared = 0;
static mutex_t g_mtx = MUTEX_INIT;
static kernel_pid_t g_main_pid;

void timer_isr(void) {
    *CLINT_CMP = *CLINT_MTIME + TICK_CYCLES;
    g_ticks++;
}

static char g_srv_stk[2048] __attribute__((aligned(16)));
static msg_t g_srv_q[4];

static void *server_thread(void *arg) {
    (void)arg;
    msg_init_queue(g_srv_q, 4);
    msg_t m, rep;
    msg_receive(&m);
    if (m.content.value == 0x1234u) {
        mutex_lock(&g_mtx);
        g_shared += 17;
        mutex_unlock(&g_mtx);
        rep.content.value = 0x5678u;
        msg_reply(&m, &rep);
    }
    while (1) { thread_yield(); }
    return NULL;
}

static char g_main_stk[2048] __attribute__((aligned(16)));
static void *main_thread(void *arg) {
    (void)arg;
    *CLINT_CMP = *CLINT_MTIME + TICK_CYCLES;
    set_csr(mie, MIP_MTIP);
    while (g_ticks < 2) { __asm__ volatile("nop"); }

    mutex_lock(&g_mtx);
    g_shared += 25;
    mutex_unlock(&g_mtx);

    kernel_pid_t srv = thread_create(
        g_srv_stk, sizeof(g_srv_stk), THREAD_PRIORITY_MAIN + 1,
        0, server_thread, NULL, "srv"
    );
    msg_t req, resp;
    req.content.value = 0x1234u;
    msg_send_receive(&req, &resp, srv);

    if (resp.content.value == 0x5678u && g_shared == 42 && g_ticks >= 2) {
        puts_u("RIOT_OS_PASS\n");
    } else {
        puts_u("RIOT_OS_FAIL\n");
    }
    while (1) { __asm__ volatile("wfi"); }
    return NULL;
}

static char g_idle_stk[1024] __attribute__((aligned(16)));
static void *idle_thread(void *arg) {
    (void)arg;
    while (1) { __asm__ volatile("wfi"); }
    return NULL;
}

extern void riscv_irq_init(void);
void kernel_init(void) {
    riscv_irq_init();
    thread_create(g_idle_stk, sizeof(g_idle_stk), THREAD_PRIORITY_IDLE, THREAD_CREATE_WOUT_YIELD, idle_thread, NULL, "idle");
    g_main_pid = thread_create(g_main_stk, sizeof(g_main_stk), THREAD_PRIORITY_MAIN, THREAD_CREATE_WOUT_YIELD, main_thread, NULL, "main");
    cpu_switch_context_exit();
}
"""


def main() -> int:
    cache_root = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
    rdir = cache_root / "RIOT"
    if not (rdir / "core/sched.c").exists():
        shutil.rmtree(rdir, ignore_errors=True)
        rdir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "git", "clone", "--depth=1", "--filter=blob:none", "--sparse",
            "https://github.com/RIOT-OS/RIOT.git", str(rdir),
        ], check=True)
        subprocess.run(["git", "-C", str(rdir), "sparse-checkout", "set", "core", "cpu/riscv_common", "sys/include"], check=True)
    elif not (rdir / "sys/include/macros").exists():
        subprocess.run(["git", "-C", str(rdir), "sparse-checkout", "add", "sys/include"], check=True)

    work = ROOT / "build/riot"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    (work / "linker.ld").write_text(RIOT_LD, encoding="utf-8", newline="\n")
    (work / "cpu.h").write_text(CPU_H, encoding="utf-8", newline="\n")
    (work / "cpu_conf.h").write_text(CPU_CONF_H, encoding="utf-8", newline="\n")
    (work / "board.h").write_text('#pragma once\n#include "cpu.h"\n', encoding="utf-8", newline="\n")
    (work / "inttypes.h").write_text('#pragma once\n#include <stdint.h>\n#define PRIu8 "u"\n#define PRIu16 "u"\n#define PRIu32 "u"\n#define PRIi16 "d"\n#define PRIx16 "x"\n#define PRIxPTR "x"\n#define PRIx32 "x"\n', encoding="utf-8", newline="\n")
    (work / "stdio.h").write_text('#pragma once\n#include <stddef.h>\nstatic inline int printf(const char *f, ...) { (void)f; return 0; }\nstatic inline int puts(const char *s) { (void)s; return 0; }\n', encoding="utf-8", newline="\n")
    (work / "string.h").write_text('#pragma once\n#include <stddef.h>\nvoid *memcpy(void *d, const void *s, size_t n);\nvoid *memset(void *d, int c, size_t n);\n', encoding="utf-8", newline="\n")
    (work / "stdlib.h").write_text('#pragma once\n#include <stddef.h>\n', encoding="utf-8", newline="\n")
    (work / "malloc.h").write_text('#pragma once\nstruct mallinfo { int uordblks; };\nstatic inline struct mallinfo mallinfo(void) { struct mallinfo m = {0}; return m; }\n', encoding="utf-8", newline="\n")
    (work / "assert.h").write_text('#pragma once\n#define assert(x) ((void)0)\n', encoding="utf-8", newline="\n")
    (work / "errno.h").write_text('#pragma once\n#define EINVAL 22\n#define ENOMEM 12\n#define EAGAIN 11\n#define EOVERFLOW 75\n#define ETIMEDOUT 110\n#define ECANCELED 125\n', encoding="utf-8", newline="\n")
    (work / "main.c").write_text(MAIN_C, encoding="utf-8", newline="\n")

    srcs = [
        rdir / "cpu/riscv_common/start.S",
        rdir / "cpu/riscv_common/thread_arch.c",
        rdir / "cpu/riscv_common/irq_arch.c",
        rdir / "cpu/riscv_common/context_frame.c",
        rdir / "core/sched.c",
        rdir / "core/thread.c",
        rdir / "core/msg.c",
        rdir / "core/mutex.c",
        rdir / "core/lib/clist.c",
        rdir / "core/lib/priority_queue.c",
        rdir / "core/lib/bitarithm.c",
        work / "main.c",
    ]
    incs = [
        f"-I{work}",
        f"-I{rdir / 'core/include'}",
        f"-I{rdir / 'core/lib/include'}",
        f"-I{rdir / 'cpu/riscv_common/include'}",
        f"-I{rdir / 'sys/include'}",
    ]
    defs = [
        "-DCPU_FAM_QEMU=1",
        "-DMODULE_CORE=1",
        "-DMODULE_CORE_MSG=1",
        "-DMODULE_CORE_MUTEX=1",
        "-DMODULE_CORE_THREAD=1",
        "-DMODULE_PERIPH_CORETIMER=1",
        "-D__RIOT_THREAD_API=1",
        "-DRISCV_ISR_STACK_SIZE=2048",
        "-DSCHED_PRIO_LEVELS=16",
        "-DARCH_WORDSIZE=32",
        "-D_Static_assert(c,m)=_Static_assert(c,m)",
    ]
    elf = work / "riot.elf"
    gcc = shutil.which("riscv64-unknown-elf-gcc")
    assert gcc, "riscv64-unknown-elf-gcc not found"
    subprocess.run([
        gcc, "-w", "-march=rv32imac_zicsr", "-mabi=ilp32", "-O2", "-ffreestanding",
        "-nostdlib", "-nostartfiles", "-fno-builtin",
        *defs, *incs, "-T", str(work / "linker.ld"),
        *[str(s) for s in srcs], "-lgcc", "-o", str(elf),
    ], check=True)

    def interact(fd: int, data: bytes, st: dict) -> bool:
        return b"RIOT_OS_PASS" in data

    _, out = run_pty(
        ["qemu-system-riscv32", "-M", "virt", "-nographic", "-bios", "none", "-kernel", str(elf)],
        timeout=30, interact=interact,
    )
    assert "RIOT_OS_PASS" in out, f"RIOT-OS failed:\n{out}"
    print("[RIOT-OS] RIOT_OS_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
