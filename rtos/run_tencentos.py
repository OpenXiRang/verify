#!/usr/bin/env python3
"""Build real upstream TencentOS tiny / TobudOS v2.5.0 (BSD-3-Clause, RV32IMAC) and run task/sem/mutex/queue/tick on QEMU virt."""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty

TOS_LD = r"""OUTPUT_ARCH("riscv")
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

TOS_START = r""".section .text.init
.globl _start
_start:
  csrw mie, zero
  la sp, _stack_top
  la t0, rv32_exception_entry
  csrw mtvec, t0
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

TOS_CONFIG_H = r"""#ifndef _TOS_CONFIG_H_
#define _TOS_CONFIG_H_
#define TOS_CFG_TASK_PRIO_MAX           10u
#define TOS_CFG_ROUND_ROBIN_EN          1u
#define TOS_CFG_OBJECT_VERIFY_EN        0u
#define TOS_CFG_TASK_DYNAMIC_CREATE_EN  0u
#define TOS_CFG_EVENT_EN                1u
#define TOS_CFG_MMBLK_EN                0u
#define TOS_CFG_MMHEAP_EN               0u
#define TOS_CFG_MUTEX_EN                1u
#define TOS_CFG_MESSAGE_QUEUE_EN        1u
#define TOS_CFG_MAIL_QUEUE_EN           0u
#define TOS_CFG_PRIORITY_MESSAGE_QUEUE_EN 0u
#define TOS_CFG_PRIORITY_MAIL_QUEUE_EN  0u
#define TOS_CFG_TIMER_EN                0u
#define TOS_CFG_PWR_MGR_EN              0u
#define TOS_CFG_TICKLESS_EN             0u
#define TOS_CFG_SEM_EN                  1u
#define TOS_CFG_TASK_STACK_DRAUGHT_DEPTH_DETACT_EN 0u
#define TOS_CFG_FAULT_BACKTRACE_EN      0u
#define TOS_CFG_IDLE_TASK_STK_SIZE      512u
#define TOS_CFG_IRQ_STK_SIZE            256u
#define TOS_CFG_CPU_TICK_PER_SECOND     1000u
#define TOS_CFG_CPU_CLOCK               10000000u
#define TOS_CFG_TIMER_AS_PROC           1u
#endif
"""

MAIN_C = r"""#include <stdint.h>
#include <stddef.h>
#include "tos_k.h"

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
size_t strlen(const char *s) { size_t n = 0; while (s[n]) n++; return n; }
char *strncpy(char *dst, const char *src, size_t n) {
    size_t i = 0;
    for (; i < n && src[i]; i++) dst[i] = src[i];
    for (; i < n; i++) dst[i] = '\0';
    return dst;
}
void *malloc(size_t n) { (void)n; return NULL; }
void *calloc(size_t c, size_t s) { (void)c; (void)s; return NULL; }
void free(void *p) { (void)p; }

static void tick_isr(void) {
    *CLINT_CMP = *CLINT_MTIME + TICK_CYCLES;
    if (tos_knl_is_running()) {
        tos_knl_irq_enter();
        tos_tick_handler();
        tos_knl_irq_leave();
    }
}

static void (*g_irq_vec[32])(void);
void *port_get_irq_vector_table(void) { return (void *)g_irq_vec; }
void port_cpu_init(void) {}
void port_systick_priority_set(uint32_t priority) { (void)priority; }

static k_task_t task_a, task_b;
static k_stack_t stk_a[512], stk_b[512];
static k_sem_t g_sem;
static k_mutex_t g_mtx;
static k_msg_q_t g_mq;
static uint8_t g_mq_pool[4 * sizeof(void *)];
static volatile uint32_t g_shared = 0;
static volatile uint32_t g_done_b = 0;

static void entry_b(void *arg) {
    (void)arg;
    void *msg = NULL;
    if (tos_msg_q_pend(&g_mq, &msg, TOS_TIME_FOREVER) == K_ERR_NONE && (uintptr_t)msg == 0xBEEFu) {
        tos_mutex_pend(&g_mtx);
        g_shared += 19;
        tos_mutex_post(&g_mtx);
        g_done_b = 1;
        tos_sem_post(&g_sem);
    }
    while (1) { tos_task_delay(50); }
}

static void entry_a(void *arg) {
    (void)arg;
    port_systick_config(TICK_CYCLES);
    tos_task_delay(3);
    tos_mutex_pend(&g_mtx);
    g_shared += 23;
    tos_mutex_post(&g_mtx);
    tos_msg_q_post(&g_mq, (void *)(uintptr_t)0xBEEFu);
    tos_sem_pend(&g_sem, TOS_TIME_FOREVER);
    if (g_done_b == 1 && g_shared == 42) {
        puts_u("TENCENTOS_TINY_PASS\n");
    } else {
        puts_u("TENCENTOS_TINY_FAIL\n");
    }
    while (1) { __asm__ volatile("wfi"); }
}

int main(void) {
    g_irq_vec[7] = tick_isr;
    tos_knl_init();
    tos_sem_create(&g_sem, 0);
    tos_mutex_create(&g_mtx);
    tos_msg_q_create(&g_mq, g_mq_pool, 4);
    tos_task_create(&task_a, "task_a", entry_a, NULL, 4, stk_a, sizeof(stk_a), 0);
    tos_task_create(&task_b, "task_b", entry_b, NULL, 3, stk_b, sizeof(stk_b), 0);
    tos_knl_start();
    while (1) {}
    return 0;
}
"""


def main() -> int:
    cache_root = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
    tdir = cache_root / "TobudOS"
    if not (tdir / "kernel/core/tos_task.c").exists():
        shutil.rmtree(tdir, ignore_errors=True)
        tdir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "git", "clone", "--depth=1", "--branch", "v2.5.0", "--filter=blob:none", "--sparse",
            "https://github.com/OpenAtomFoundation/TobudOS.git", str(tdir),
        ], check=True)
        subprocess.run(["git", "-C", str(tdir), "sparse-checkout", "set", "kernel", "arch/risc-v"], check=True)

    work = ROOT / "build/tencentos"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    (work / "linker.ld").write_text(TOS_LD, encoding="utf-8", newline="\n")
    (work / "start.S").write_text(TOS_START, encoding="utf-8", newline="\n")
    (work / "tos_config.h").write_text(TOS_CONFIG_H, encoding="utf-8", newline="\n")
    (work / "main.c").write_text(MAIN_C, encoding="utf-8", newline="\n")
    (work / "stdio.h").write_text('#pragma once\n#include <stddef.h>\n#include <stdarg.h>\nstatic inline int printf(const char *f, ...) { (void)f; return 0; }\nstatic inline int vsnprintf(char *b, size_t n, const char *f, va_list ap) { (void)b; (void)n; (void)f; (void)ap; return 0; }\nstatic inline int snprintf(char *b, size_t n, const char *f, ...) { (void)b; (void)n; (void)f; return 0; }\nstatic inline int puts(const char *s) { (void)s; return 0; }\n', encoding="utf-8", newline="\n")
    (work / "string.h").write_text('#pragma once\n#include <stddef.h>\nvoid *memcpy(void *d, const void *s, size_t n);\nvoid *memset(void *d, int c, size_t n);\nsize_t strlen(const char *s);\nchar *strncpy(char *d, const char *s, size_t n);\n', encoding="utf-8", newline="\n")
    (work / "stdlib.h").write_text('#pragma once\n#include <stddef.h>\nvoid *malloc(size_t n);\nvoid *calloc(size_t c, size_t s);\nvoid free(void *p);\n', encoding="utf-8", newline="\n")

    port_dir = tdir / "arch/risc-v/rv32i/gcc"
    srcs = [
        work / "start.S",
        work / "main.c",
        tdir / "arch/risc-v/common/tos_cpu.c",
        port_dir / "port_c.c",
        port_dir / "port_s.S",
    ]
    for fn in (
        "tos_global.c", "tos_task.c", "tos_sched.c", "tos_sys.c", "tos_tick.c",
        "tos_time.c", "tos_pend.c", "tos_sem.c", "tos_mutex.c", "tos_event.c",
        "tos_message_queue.c", "tos_ring_queue.c", "tos_robin.c", "tos_bitmap.c",
    ):
        srcs.append(tdir / "kernel/core" / fn)

    incs = [
        f"-I{work}",
        f"-I{tdir / 'kernel/core/include'}",
        f"-I{tdir / 'arch/risc-v/common/include'}",
        f"-I{tdir / 'arch/risc-v/spike/gcc'}",
        f"-I{port_dir}",
    ]
    elf = work / "tencentos.elf"
    gcc = shutil.which("riscv64-unknown-elf-gcc")
    assert gcc, "riscv64-unknown-elf-gcc not found"
    subprocess.run([
        gcc, "-march=rv32imac_zicsr", "-mabi=ilp32", "-O2", "-ffreestanding",
        "-nostdlib", "-nostartfiles", "-fno-builtin",
        *incs, "-T", str(work / "linker.ld"),
        *[str(s) for s in srcs], "-lgcc", "-o", str(elf),
    ], check=True)

    def interact(fd: int, data: bytes, st: dict) -> bool:
        return b"TENCENTOS_TINY_PASS" in data

    _, out = run_pty(
        ["qemu-system-riscv32", "-M", "virt", "-nographic", "-bios", "none", "-kernel", str(elf)],
        timeout=30, interact=interact,
    )
    assert "TENCENTOS_TINY_PASS" in out, f"TencentOS tiny failed:\n{out}"
    print("[TencentOS-tiny] TENCENTOS_TINY_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
