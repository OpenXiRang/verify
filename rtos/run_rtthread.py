#!/usr/bin/env python3
"""Build real upstream RT-Thread (Nano RISC-V 64) and run thread+sem+mq+timer test on QEMU virt."""
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty

RTT_LD = r"""OUTPUT_ARCH("riscv")
ENTRY(_start)
SECTIONS {
  . = 0x80000000;
  .text : { *(.text.init) *(.text*) }
  .rodata : { *(.rodata*) }
  .data : { *(.data*) }
  .bss : { __bss_start = .; *(.bss*) *(COMMON) __bss_end = .; }
  . = ALIGN(16);
  _stack_top = . + 0x8000;
  _heap_start = _stack_top;
  _heap_end = _heap_start + 0x40000;
}
"""

RTT_START = r"""#include "cpuport.h"

.section .text.init
.globl _start
_start:
  csrw mie, zero
  la sp, _stack_top
  la t0, trap_entry
  csrw mtvec, t0
  la t0, __bss_start
  la t1, __bss_end
1:
  bge t0, t1, 2f
  sd zero, 0(t0)
  addi t0, t0, 8
  j 1b
2:
  call rtthread_startup
3:
  wfi
  j 3b

.section .text
.align 4
.globl trap_entry
trap_entry:
  addi sp, sp, -32 * REGBYTES
  STORE x1,   1 * REGBYTES(sp)
  csrr  x1,   mstatus
  STORE x1,   2 * REGBYTES(sp)
  csrr  x1,   mepc
  STORE x1,   0 * REGBYTES(sp)
  STORE x4,   4 * REGBYTES(sp)
  STORE x5,   5 * REGBYTES(sp)
  STORE x6,   6 * REGBYTES(sp)
  STORE x7,   7 * REGBYTES(sp)
  STORE x8,   8 * REGBYTES(sp)
  STORE x9,   9 * REGBYTES(sp)
  STORE x10, 10 * REGBYTES(sp)
  STORE x11, 11 * REGBYTES(sp)
  STORE x12, 12 * REGBYTES(sp)
  STORE x13, 13 * REGBYTES(sp)
  STORE x14, 14 * REGBYTES(sp)
  STORE x15, 15 * REGBYTES(sp)
  STORE x16, 16 * REGBYTES(sp)
  STORE x17, 17 * REGBYTES(sp)
  STORE x18, 18 * REGBYTES(sp)
  STORE x19, 19 * REGBYTES(sp)
  STORE x20, 20 * REGBYTES(sp)
  STORE x21, 21 * REGBYTES(sp)
  STORE x22, 22 * REGBYTES(sp)
  STORE x23, 23 * REGBYTES(sp)
  STORE x24, 24 * REGBYTES(sp)
  STORE x25, 25 * REGBYTES(sp)
  STORE x26, 26 * REGBYTES(sp)
  STORE x27, 27 * REGBYTES(sp)
  STORE x28, 28 * REGBYTES(sp)
  STORE x29, 29 * REGBYTES(sp)
  STORE x30, 30 * REGBYTES(sp)
  STORE x31, 31 * REGBYTES(sp)

  mv s0, sp
  la sp, _stack_top
  call rt_interrupt_enter
  csrr a0, mcause
  csrr a1, mepc
  call handle_trap
  call rt_interrupt_leave
  mv sp, s0

  la s0, rt_thread_switch_interrupt_flag
  lw s2, 0(s0)
  beqz s2, 1f
  sw zero, 0(s0)

  la s0, rt_interrupt_from_thread
  LOAD s1, 0(s0)
  STORE sp, 0(s1)

  la s0, rt_interrupt_to_thread
  LOAD s1, 0(s0)
  LOAD sp, 0(s1)
1:
  tail rt_hw_context_switch_exit
"""

RTT_CFG = r"""#ifndef RT_CONFIG_H__
#define RT_CONFIG_H__
#define ARCH_CPU_64BIT
#define RT_NAME_MAX 8
#define RT_ALIGN_SIZE 8
#define RT_THREAD_PRIORITY_MAX 32
#define RT_TICK_PER_SECOND 1000
#define RT_USING_SEMAPHORE
#define RT_USING_MUTEX
#define RT_USING_MESSAGEQUEUE
#define RT_USING_HEAP
#define RT_USING_SMALL_MEM
#define RT_USING_SMALL_MEM_AS_HEAP
#define RT_USING_USER_MAIN
#define RT_MAIN_THREAD_STACK_SIZE 2048
#define RT_MAIN_THREAD_PRIORITY 10
#define IDLE_THREAD_STACK_SIZE 2048
#define RT_USING_CONSOLE
#define RT_CONSOLEBUF_SIZE 128
#endif
"""

RTT_MAIN = r"""#include <rtthread.h>
#include <rthw.h>
#include <stdint.h>

#define UART_BASE   0x10000000UL
#define SYSCON_BASE 0x00100000UL
#define CLINT_MTIME    (*(volatile uint64_t *)0x0200BFF8UL)
#define CLINT_MTIMECMP (*(volatile uint64_t *)0x02004000UL)

extern uint8_t _heap_start[], _heap_end[];

void rt_hw_console_output(const char *str) {
    while (*str) {
        while ((*(volatile uint8_t *)(UART_BASE + 5) & 0x20) == 0) {}
        *(volatile uint8_t *)UART_BASE = (uint8_t)*str++;
    }
}

void handle_trap(rt_ubase_t mcause, rt_ubase_t mepc) {
    if ((mcause >> 63) == 0) {
        rt_kprintf("TRAP mcause=%lx mepc=%lx\n", (unsigned long)mcause, (unsigned long)mepc);
        *(volatile uint32_t *)SYSCON_BASE = 0x13333U;
        while (1) {}
    }
    CLINT_MTIMECMP = CLINT_MTIME + 10000ULL;
    rt_tick_increase();
}

static struct rt_semaphore sem;
static struct rt_messagequeue mq;
static rt_uint8_t mq_pool[128];

static void t_prod(void *p) {
    (void)p;
    for (rt_uint32_t i = 1; i <= 4; i++) {
        rt_mq_send(&mq, &i, sizeof(i));
        rt_thread_mdelay(2);
    }
    rt_sem_release(&sem);
}

static void t_cons(void *p) {
    (void)p;
    rt_uint32_t sum = 0, v = 0;
    for (int i = 0; i < 4; i++) {
        rt_mq_recv(&mq, &v, sizeof(v), RT_WAITING_FOREVER);
        sum += v;
    }
    rt_sem_take(&sem, RT_WAITING_FOREVER);
    if (sum == 10) {
        rt_kprintf("RTTHREAD_RTOS_PASS\n");
        *(volatile uint32_t *)SYSCON_BASE = 0x5555U;
    } else {
        rt_kprintf("RTTHREAD_RTOS_FAIL\n");
        *(volatile uint32_t *)SYSCON_BASE = 0x13333U;
    }
}

void rt_hw_board_init(void) {
    rt_system_heap_init(_heap_start, _heap_end);
}

int main(void) {
    rt_kprintf("Booting RT-Thread...\n");
    rt_sem_init(&sem, "sem", 0, RT_IPC_FLAG_FIFO);
    rt_mq_init(&mq, "mq", mq_pool, sizeof(rt_uint32_t), sizeof(mq_pool), RT_IPC_FLAG_FIFO);
    rt_thread_t t1 = rt_thread_create("p", t_prod, RT_NULL, 2048, 10, 5);
    rt_thread_t t2 = rt_thread_create("c", t_cons, RT_NULL, 2048, 10, 5);
    rt_thread_startup(t1);
    rt_thread_startup(t2);
    CLINT_MTIMECMP = CLINT_MTIME + 50000ULL;
    __asm__ volatile("csrs mie, %0" :: "r"(1UL << 7));
    return 0;
}
"""


def main() -> int:
    cache = pathlib.Path("/tmp/os-cache/rtthread-nano")
    if not (cache / ".git").exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--depth=1", "https://github.com/RT-Thread/rtthread-nano.git", str(cache)], check=True)

    work = ROOT / "build/rtthread"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    (work / "rtconfig.h").write_text(RTT_CFG, encoding="utf-8")
    (work / "link.ld").write_text(RTT_LD, encoding="utf-8")
    (work / "start.S").write_text(RTT_START, encoding="utf-8")
    (work / "main.c").write_text(RTT_MAIN, encoding="utf-8")
    (work / "stdlib.h").write_text("#ifndef _S\n#define _S\n#include <stddef.h>\n#endif\n", encoding="utf-8")
    (work / "string.h").write_text("#ifndef _ST\n#define _ST\n#include <stddef.h>\nvoid *memset(void*,int,size_t);void *memcpy(void*,const void*,size_t);int memcmp(const void*,const void*,size_t);size_t strlen(const char*);\n#endif\n", encoding="utf-8")
    (work / "mini_libc.c").write_text("#include <stddef.h>\n#include <stdint.h>\nvoid *memset(void*s,int c,size_t n){uint8_t*p=s;while(n--)*p++=(uint8_t)c;return s;}\nvoid *memcpy(void*d,const void*s,size_t n){uint8_t*a=d;const uint8_t*b=s;while(n--)*a++=*b++;return d;}\nint memcmp(const void*a,const void*b,size_t n){const uint8_t*x=a,*y=b;while(n--){if(*x!=*y)return *x-*y;x++;y++;}return 0;}\nsize_t strlen(const char*s){size_t n=0;while(s[n])n++;return n;}\n", encoding="utf-8")

    kdir = cache / "rt-thread"
    port_dir = kdir / "libcpu/risc-v/common"
    srcs = [
        str(work / "start.S"),
        str(port_dir / "context_gcc.S"),
        str(port_dir / "cpuport.c"),
        str(work / "mini_libc.c"),
        str(work / "main.c"),
    ]
    srcs.extend(str(p) for p in sorted(kdir.glob("src/*.c")))
    elf = work / "rtthread.elf"
    subprocess.run([
        "riscv64-unknown-elf-gcc", "-march=rv64imac_zicsr", "-mabi=lp64",
        "-Os", "-ffreestanding", "-nostdlib", "-mcmodel=medany",
        "-Wl,-T," + str(work / "link.ld"),
        "-I", str(work),
        "-I", str(port_dir),
        "-I", str(kdir / "include"),
        "-I", str(kdir / "include/libc"),
        *srcs, "-lgcc", "-o", str(elf),
    ], check=True)

    rc, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-m", "64M", "-nographic",
        "-bios", "none", "-kernel", str(elf),
    ], timeout=30)
    assert rc == 0 and "RTTHREAD_RTOS_PASS" in out, f"RT-Thread failed rc={rc}:\n{out}"
    print("[RT-Thread] RTTHREAD_RTOS_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
