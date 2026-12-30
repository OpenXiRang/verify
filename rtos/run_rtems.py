#!/usr/bin/env python3
"""Compile and boot upstream RTEMS SuperCore (chain, rbtree, heap, watchdog, rv64 context switch) on QEMU."""
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]

RTEMS_LD = r"""
OUTPUT_ARCH(riscv)
ENTRY(_start)
SECTIONS {
    . = 0x80000000;
    .text : { *(.text.entry) *(.text*) }
    .rodata : { *(.rodata*) }
    .data : { *(.data*) }
    . = ALIGN(16);
    __bss_start = .;
    .bss : { *(.bss*) *(COMMON) }
    . = ALIGN(16);
    __bss_end = .;
    . = ALIGN(16);
    _stack_top = . + 0x10000;
}
"""

CPUOPTS_H = r"""#pragma once
#define RTEMS_VERSION_MAJOR 7
#define RTEMS_VERSION_MINOR 0
#define RTEMS_VERSION_REVISION 0
#define CPU_HARWARE_FP 0
"""

ENCODING_H = r"""#pragma once
#define MSTATUS_MIE   0x00000008UL
#define MSTATUS_SIE   0x00000002UL
#define MSTATUS_MPP   0x00001800UL
#define MSTATUS_FS    0x00006000UL
#define MSTATUS_VS    0x00000600UL
#define MIP_SEIP      (1UL << 9)
#define MIP_MTIP      (1UL << 7)
#define MIP_MSIP      (1UL << 3)
#ifndef __ASSEMBLER__
#define read_csr(reg) ({ unsigned long __tmp; __asm__ volatile("csrr %0, " #reg : "=r"(__tmp)); __tmp; })
#define write_csr(reg, val) ({ __asm__ volatile("csrw " #reg ", %0" :: "rK"(val)); })
#define set_csr(reg, bit) ({ unsigned long __tmp; __asm__ volatile("csrrs %0, " #reg ", %1" : "=r"(__tmp) : "rK"(bit)); __tmp; })
#define clear_csr(reg, bit) ({ unsigned long __tmp; __asm__ volatile("csrrc %0, " #reg ", %1" : "=r"(__tmp) : "rK"(bit)); __tmp; })
#endif
"""

START_S = r"""
.section .text.entry, "ax"
.global _start
_start:
    la sp, _stack_top
    la t0, __bss_start
    la t1, __bss_end
1:  bgeu t0, t1, 2f
    sd zero, 0(t0)
    addi t0, t0, 8
    j 1b
2:
    la t0, trap_vector
    csrw mtvec, t0
    call rtems_verify_main
3:  wfi
    j 3b

.align 4
trap_vector:
    addi sp, sp, -128
    sd ra, 0(sp)
    sd a0, 8(sp)
    sd a1, 16(sp)
    sd a2, 24(sp)
    sd a3, 32(sp)
    sd a4, 40(sp)
    sd a5, 48(sp)
    sd t0, 56(sp)
    sd t1, 64(sp)
    sd t2, 72(sp)
    call rtems_trap_handler
    ld ra, 0(sp)
    ld a0, 8(sp)
    ld a1, 16(sp)
    ld a2, 24(sp)
    ld a3, 32(sp)
    ld a4, 40(sp)
    ld a5, 48(sp)
    ld t0, 56(sp)
    ld t1, 64(sp)
    ld t2, 72(sp)
    addi sp, sp, 128
    mret
"""

MAIN_C = r"""
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>

#include <rtems/score/chain.h>
#include <rtems/score/chainimpl.h>
#include <rtems/score/rbtree.h>
#include <rtems/score/rbtreeimpl.h>
#include <rtems/score/heap.h>
#include <rtems/score/heapimpl.h>
#include <rtems/score/watchdog.h>
#include <rtems/score/watchdogimpl.h>
#include <rtems/score/cpu.h>
#include <rtems/score/interr.h>

#define UART0       ((volatile uint8_t *)0x10000000UL)
#define CLINT_MTIME ((volatile uint64_t *)0x0200BFF8UL)
#define CLINT_CMP   ((volatile uint64_t *)0x02004000UL)
#define TICK_DELTA  50000UL

static void uart_puts(const char *s) {
    while (*s) *UART0 = (uint8_t)*s++;
}

void *memcpy(void *d, const void *s, size_t n) {
    uint8_t *dd = (uint8_t *)d;
    const uint8_t *ss = (const uint8_t *)s;
    while (n--) *dd++ = *ss++;
    return d;
}

void *memset(void *d, int c, size_t n) {
    uint8_t *dd = (uint8_t *)d;
    while (n--) *dd++ = (uint8_t)c;
    return d;
}

/* Required RTEMS runtime instances for standalone SuperCore */
Per_CPU_Control_envelope _Per_CPU_Information[1];
volatile Watchdog_Interval _Watchdog_Ticks_since_boot = 0;
const struct {
    uintptr_t data_begin;
    uintptr_t data_end;
    uintptr_t bss_begin;
    uintptr_t bss_end;
    uintptr_t size;
    uintptr_t alignment;
} _TLS_Configuration = {0};

RTEMS_NO_RETURN void _Internal_error(Internal_errors_Core_list core_error) {
    (void)core_error;
    uart_puts("RTEMS_INTERNAL_ERROR\n");
    while (1) {}
}

RTEMS_NO_RETURN void _Terminate(Internal_errors_Source source, Internal_errors_t error) {
    (void)source;
    (void)error;
    uart_puts("RTEMS_TERMINATE\n");
    while (1) {}
}

/* --- 1. Chain test --- */
typedef struct {
    Chain_Node node;
    uint32_t id;
} TestChainItem;

static bool test_chain(void) {
    Chain_Control chain;
    TestChainItem items[4];
    _Chain_Initialize_empty(&chain);
    for (uint32_t i = 0; i < 4; i++) {
        items[i].id = i + 10;
        _Chain_Append_unprotected(&chain, &items[i].node);
    }
    if (_Chain_Node_count_unprotected(&chain) != 4) return false;
    uint32_t expected = 10;
    while (!_Chain_Is_empty(&chain)) {
        TestChainItem *it = (TestChainItem *)_Chain_Get_first_unprotected(&chain);
        if (it->id != expected++) return false;
    }
    return expected == 14;
}

/* --- 2. RBTree test --- */
typedef struct {
    RBTree_Node node;
    int key;
} TestRBItem;

static bool rb_less(const void *key, const RBTree_Node *node) {
    int k = *(const int *)key;
    const TestRBItem *it = (const TestRBItem *)node;
    return k < it->key;
}

static bool test_rbtree(void) {
    RBTree_Control tree;
    _RBTree_Initialize_empty(&tree);
    int keys[5] = {42, 7, 99, 13, 25};
    TestRBItem items[5];
    for (int i = 0; i < 5; i++) {
        items[i].key = keys[i];
        _RBTree_Initialize_node(&items[i].node);
        _RBTree_Insert_inline(&tree, &items[i].node, &items[i].key, rb_less);
    }
    RBTree_Node *min_n = _RBTree_Minimum(&tree);
    RBTree_Node *max_n = _RBTree_Maximum(&tree);
    if (!min_n || !max_n) return false;
    if (((TestRBItem *)min_n)->key != 7) return false;
    if (((TestRBItem *)max_n)->key != 99) return false;
    _RBTree_Extract(&tree, min_n);
    min_n = _RBTree_Minimum(&tree);
    return min_n && ((TestRBItem *)min_n)->key == 13;
}

/* --- 3. Heap allocator test --- */
static uint8_t heap_buf[32768] __attribute__((aligned(16)));

static bool test_heap(void) {
    Heap_Control heap;
    uintptr_t sz = _Heap_Initialize(&heap, heap_buf, sizeof(heap_buf), 0);
    if (sz < 16384) return false;
    void *p1 = _Heap_Allocate(&heap, 128);
    void *p2 = _Heap_Allocate(&heap, 256);
    if (!p1 || !p2 || p1 == p2) return false;
    memset(p1, 0xA5, 128);
    memset(p2, 0x5A, 256);
    if (((uint8_t *)p1)[127] != 0xA5 || ((uint8_t *)p2)[255] != 0x5A) return false;
    return _Heap_Free(&heap, p1) && _Heap_Free(&heap, p2);
}

/* --- 4. Watchdog timer wheel + CLINT IRQ --- */
static Watchdog_Header wd_header;
static Watchdog_Control wd_ctrl;
static volatile uint32_t wd_fired = 0;
static volatile uint32_t irq_ticks = 0;

static void wd_cb(Watchdog_Control *w, unsigned int id) {
    (void)w;
    (void)id;
    wd_fired = 1;
}

void rtems_trap_handler(void) {
    uint64_t mcause;
    asm volatile("csrr %0, mcause" : "=r"(mcause));
    if (mcause == ((1ULL << 63) | 7ULL)) {
        irq_ticks++;
        *CLINT_CMP = *CLINT_MTIME + TICK_DELTA;
        Watchdog_Control *first = (Watchdog_Control *)wd_header.first;
        if (first) {
            ISR_lock_Context lctx;
            _Watchdog_Tickle(&wd_header, first, (uint64_t)irq_ticks, NULL, &lctx);
        }
    } else {
        uart_puts("RTEMS_UNEXPECTED_TRAP\n");
        while (1) {}
    }
}

static bool test_watchdog(void) {
    _Watchdog_Header_initialize(&wd_header);
    _Watchdog_Initialize(&wd_ctrl, wd_cb);
    _Watchdog_Insert(&wd_header, &wd_ctrl, 3);

    *CLINT_CMP = *CLINT_MTIME + TICK_DELTA;
    asm volatile("csrs mie, %0" :: "r"(1ULL << 7)); /* MTIE */
    asm volatile("csrs mstatus, %0" :: "r"(1ULL << 3)); /* MIE */

    uint64_t spins = 0;
    while (!wd_fired && spins++ < 50000000ULL) {
        asm volatile("nop");
    }
    asm volatile("csrc mstatus, %0" :: "r"(1ULL << 3));
    return wd_fired == 1 && irq_ticks >= 3;
}

/* --- 5. Real RTEMS RISC-V _CPU_Context_switch --- */
static Context_Control ctx_main;
static Context_Control ctx_worker;
static uint8_t worker_stack[8192] __attribute__((aligned(16)));
static volatile uint32_t worker_hits = 0;

static void worker_entry(void) {
    for (int i = 0; i < 3; i++) {
        worker_hits++;
        _CPU_Context_switch(&ctx_worker, &ctx_main);
    }
    while (1) {}
}

static bool test_context_switch(void) {
    _CPU_Context_Initialize(
        &ctx_worker,
        worker_stack,
        sizeof(worker_stack),
        0,
        (void *)worker_entry,
        false,
        NULL
    );
    for (int i = 0; i < 3; i++) {
        _CPU_Context_switch(&ctx_main, &ctx_worker);
    }
    return worker_hits == 3;
}

void rtems_verify_main(void) {
    bool ok_chain = test_chain();
    bool ok_rb = test_rbtree();
    bool ok_heap = test_heap();
    bool ok_wd = test_watchdog();
    bool ok_ctx = test_context_switch();

    if (ok_chain && ok_rb && ok_heap && ok_wd && ok_ctx) {
        uart_puts("RTEMS_RTOS_PASS\n");
    } else {
        uart_puts("RTEMS_RTOS_FAIL\n");
    }
    /* Power off QEMU virt via sifive_test */
    *(volatile uint32_t *)0x100000UL = 0x5555U;
    while (1) {}
}
"""


def main() -> int:
    cache_root = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
    rdir = cache_root / "rtems"
    if not (rdir / "cpukit/score/src/chain.c").exists():
        shutil.rmtree(rdir, ignore_errors=True)
        rdir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "git", "clone", "--depth=1", "--filter=blob:none", "--sparse",
            "https://github.com/RTEMS/rtems.git", str(rdir),
        ], check=True)
        subprocess.run([
            "git", "-C", str(rdir), "sparse-checkout", "set",
            "cpukit/include", "cpukit/score/src", "cpukit/score/cpu/riscv",
        ], check=True)

    work = ROOT / "build/rtems"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    inc_shim = work / "shim"
    (inc_shim / "rtems/score").mkdir(parents=True)
    (inc_shim / "rtems/score/cpuopts.h").write_text(CPUOPTS_H, encoding="utf-8", newline="\n")
    (inc_shim / "encoding.h").write_text(ENCODING_H, encoding="utf-8", newline="\n")
    (inc_shim / "sys").mkdir(parents=True, exist_ok=True)
    (inc_shim / "sys/types.h").write_text("#pragma once\n#include <stddef.h>\n#include <stdint.h>\ntypedef int64_t time_t;\ntypedef long ssize_t;\ntypedef uint32_t id_t;\ntypedef uint32_t pid_t;\ntypedef uint32_t clockid_t;\n", encoding="utf-8", newline="\n")
    (inc_shim / "sys/timespec.h").write_text("#pragma once\n#include <time.h>\nstruct bintime { time_t sec; uint64_t frac; };\n", encoding="utf-8", newline="\n")
    (inc_shim / "sys/lock.h").write_text("#pragma once\n#include <stdint.h>\nstruct _Mutex_Control { uintptr_t _v; };\nstruct _Mutex_recursive_Control { struct _Mutex_Control _Mutex; uint32_t _nest_level; };\n", encoding="utf-8", newline="\n")
    (inc_shim / "errno.h").write_text("#pragma once\n#define EPERM 1\n#define ENOENT 2\n#define EBADF 9\n#define EAGAIN 11\n#define ENOMEM 12\n#define EACCES 13\n#define EFAULT 14\n#define EBUSY 16\n#define EEXIST 17\n#define EINVAL 22\n#define ENOSPC 28\n#define ERANGE 34\n#define EDEADLK 35\n#define ENOSYS 38\n#define EMSGSIZE 90\n#define EOVERFLOW 75\n#define ENOTSUP 95\n#define ETIMEDOUT 110\n#define ECANCELED 125\n#define EINTR 4\n", encoding="utf-8", newline="\n")
    (inc_shim / "pthread.h").write_text("#pragma once\n#include <stdint.h>\ntypedef uintptr_t pthread_t;\n#define PTHREAD_BARRIER_SERIAL_THREAD -1\n", encoding="utf-8", newline="\n")
    (inc_shim / "sys/time.h").write_text("#pragma once\n#include <sys/timespec.h>\nstruct timeval { time_t tv_sec; long tv_usec; };\ntypedef int64_t sbintime_t;\n#define SBT_1S ((sbintime_t)1 << 32)\nstatic inline sbintime_t tstosbt(struct timespec ts) { return ((sbintime_t)ts.tv_sec << 32) | (sbintime_t)ts.tv_nsec; }\nstatic inline struct timespec sbttots(sbintime_t sbt) { struct timespec ts = { sbt >> 32, (long)(sbt & 0xffffffff) }; return ts; }\nstatic inline struct timeval sbttotv(sbintime_t sbt) { struct timeval tv = { sbt >> 32, (long)((sbt & 0xffffffff) / 1000) }; return tv; }\n", encoding="utf-8", newline="\n")
    (inc_shim / "sys/_timespec.h").write_text("#pragma once\n#include <time.h>\n", encoding="utf-8", newline="\n")
    (inc_shim / "sys/_timeval.h").write_text("#pragma once\n#include <sys/time.h>\n", encoding="utf-8", newline="\n")
    (inc_shim / "sys/timetc.h").write_text("#pragma once\n#include <sys/time.h>\nstruct timecounter { const char *tc_name; };\n", encoding="utf-8", newline="\n")
    (inc_shim / "machine").mkdir(parents=True, exist_ok=True)
    (inc_shim / "machine/_timecounter.h").write_text("#pragma once\n#include <sys/time.h>\nstatic inline void _Timecounter_Nanotime(struct timespec *t) { t->tv_sec = 0; t->tv_nsec = 0; }\nstatic inline void _Timecounter_Getnanotime(struct timespec *t) { t->tv_sec = 0; t->tv_nsec = 0; }\nstatic inline void _Timecounter_Nanouptime(struct timespec *t) { t->tv_sec = 0; t->tv_nsec = 0; }\nstatic inline void _Timecounter_Getnanouptime(struct timespec *t) { t->tv_sec = 0; t->tv_nsec = 0; }\nstatic inline void _Timecounter_Microtime(struct timeval *t) { t->tv_sec = 0; t->tv_usec = 0; }\nstatic inline sbintime_t _Timecounter_Sbinuptime(void) { return 0; }\n#define _Timecounter_Time_second 0\n", encoding="utf-8", newline="\n")
    (inc_shim / "sys/cpuset.h").write_text("#pragma once\n#include <stdint.h>\n#include <sys/_bitset.h>\n#define _BITSET_BITS 64\ntypedef struct { uint64_t __bits[1]; } cpu_set_t;\n", encoding="utf-8", newline="\n")
    (inc_shim / "sys/_bitset.h").write_text(
        "#pragma once\n"
        "#define __BITSET_DEFINE(t, _s) struct t { unsigned long __bits[1]; }\n"
        "#define BITSET_DEFINE(t, _s) __BITSET_DEFINE(t, _s)\n"
        "#define __bitset_words(n) 0\n"
        "#define BIT_ZERO(s, p) ((p)->__bits[0] = 0)\n"
        "#define BIT_FILL(s, p) ((p)->__bits[0] = ~0UL)\n"
        "#define BIT_EMPTY(s, p) ((p)->__bits[0] == 0)\n"
        "#define BIT_COPY(s, f, t) ((t)->__bits[0] = (f)->__bits[0])\n"
        "#define BIT_SET(s, n, p) ((p)->__bits[0] |= (1UL << (n)))\n"
        "#define BIT_CLR(s, n, p) ((p)->__bits[0] &= ~(1UL << (n)))\n"
        "#define BIT_ISSET(s, n, p) (((p)->__bits[0] & (1UL << (n))) != 0)\n"
        "#define BIT_SETOF(s, n, p) ((p)->__bits[0] = (1UL << (n)))\n"
        "#define BIT_CMP(s, a, b) ((a)->__bits[0] != (b)->__bits[0])\n"
        "#define BIT_AND2(s, d, a, b) ((d)->__bits[0] = (a)->__bits[0] & (b)->__bits[0])\n"
        "#define __BIT_ANDNOT2(s, d, a, b) ((d)->__bits[0] = (a)->__bits[0] & ~(b)->__bits[0])\n"
        "#define BIT_OR2(s, d, a, b) ((d)->__bits[0] = (a)->__bits[0] | (b)->__bits[0])\n"
        "#define BIT_XOR2(s, d, a, b) ((d)->__bits[0] = (a)->__bits[0] ^ (b)->__bits[0])\n"
        "#define BIT_COUNT(s, p) __builtin_popcountl((p)->__bits[0])\n"
        "#define BIT_OVERLAP(s, a, b) (((a)->__bits[0] & (b)->__bits[0]) != 0)\n"
        "#define BIT_SUBSET(s, a, b) (((a)->__bits[0] & ~(b)->__bits[0]) == 0)\n"
        "#define BIT_FLS(s, p) ((p)->__bits[0] ? (64 - __builtin_clzl((p)->__bits[0])) : 0)\n"
        "#define BIT_FFS(s, p) ((p)->__bits[0] ? (__builtin_ctzl((p)->__bits[0]) + 1) : 0)\n",
        encoding="utf-8", newline="\n"
    )
    (inc_shim / "time.h").write_text("#pragma once\n#include <sys/types.h>\nstruct timespec { time_t tv_sec; long tv_nsec; };\n", encoding="utf-8", newline="\n")
    (inc_shim / "string.h").write_text("#pragma once\n#include <stddef.h>\nvoid *memcpy(void *d, const void *s, size_t n);\nvoid *memset(void *d, int c, size_t n);\nstatic inline size_t strlen(const char *s) { size_t n = 0; while (*s++) n++; return n; }\n", encoding="utf-8", newline="\n")
    (inc_shim / "strings.h").write_text("#pragma once\n#include <string.h>\nstatic inline int ffs(int x) { return __builtin_ffs(x); }\n", encoding="utf-8", newline="\n")

    (work / "linker.ld").write_text(RTEMS_LD, encoding="utf-8", newline="\n")
    (work / "start.S").write_text(START_S, encoding="utf-8", newline="\n")
    (work / "main.c").write_text(MAIN_C, encoding="utf-8", newline="\n")

    score_dir = rdir / "cpukit/score/src"
    rv_dir = rdir / "cpukit/score/cpu/riscv"
    srcs = [
        str(work / "start.S"),
        str(work / "main.c"),
        str(rv_dir / "riscv-context-switch.S"),
        str(rv_dir / "riscv-context-initialize.c"),
        str(score_dir / "chain.c"),
        str(score_dir / "chainnodecount.c"),
        str(score_dir / "rbtreeinsert.c"),
        str(score_dir / "rbtreeextract.c"),
        str(score_dir / "rbtreemin.c"),
        str(score_dir / "rbtreemax.c"),
        str(score_dir / "rbtreenext.c"),
        str(score_dir / "heap.c"),
        str(score_dir / "heapallocate.c"),
        str(score_dir / "heapfree.c"),
        str(score_dir / "watchdoginsert.c"),
        str(score_dir / "watchdogremove.c"),
        str(score_dir / "watchdogtick.c"),
    ]
    srcs = [s for s in srcs if pathlib.Path(s).exists()]

    cmd = [
        "riscv64-unknown-elf-gcc",
        "-march=rv64imac_zicsr", "-mabi=lp64",
        "-Os", "-ffreestanding", "-nostdlib", "-fno-pic", "-fno-pie", "-mcmodel=medany",
        "-DRTEMS_SCORE_STANDALONE=1",
        "-DRISCV_BOOT_HARTID=0",
        f"-I{inc_shim}",
        f"-I{rdir / 'cpukit/include'}",
        f"-I{rv_dir / 'include'}",
        "-T", str(work / "linker.ld"),
        *srcs,
        "-o", str(work / "rtems.elf"),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        sys.stderr.write(res.stdout + res.stderr)
        return res.returncode

    qemu = subprocess.run(
        [
            "qemu-system-riscv64",
            "-M", "virt", "-m", "128M",
            "-nographic", "-bios", "none",
            "-kernel", str(work / "rtems.elf"),
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    sys.stdout.write(qemu.stdout)
    if "RTEMS_RTOS_PASS" not in qemu.stdout:
        sys.stderr.write(qemu.stderr)
        print("[RTEMS] FAIL", file=sys.stderr)
        return 1
    print("[RTEMS] RTEMS_RTOS_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
