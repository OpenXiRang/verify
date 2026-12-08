#!/usr/bin/env python3
"""Build real upstream Eclipse ThreadX (RISC-V 64 GNU port) and run threads+queue+sem+tick on QEMU virt."""
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty

TX_LD = """OUTPUT_ARCH("riscv")
ENTRY(_start)
SECTIONS {
  . = 0x80000000;
  .text : { *(.text.init) *(.text*) }
  .rodata : { *(.rodata*) }
  .data : { *(.data*) }
  .bss : { __bss_start = .; *(.bss*) *(COMMON) __bss_end = .; }
  . = ALIGN(16);
  _stack_top = . + 0x8000;
  _free_mem = _stack_top;
}
"""

TX_START = r""".section .text.init
.globl _start
_start:
  csrw mie, zero
  la sp, _stack_top
  la t0, __tx_trap_entry
  csrw mtvec, t0
  la t0, __bss_start
  la t1, __bss_end
1:
  bge t0, t1, 2f
  sd zero, 0(t0)
  addi t0, t0, 8
  j 1b
2:
  call main
3:
  wfi
  j 3b

.section .text
.align 4
__tx_trap_entry:
  addi sp, sp, -32*8
  sd ra, 28*8(sp)
  sd t0, 27*8(sp)
  sd t1, 26*8(sp)
  sd t2, 25*8(sp)
  li t0, 0x0200BFF8
  ld t1, 0(t0)
  li t2, 10000
  add t1, t1, t2
  li t0, 0x02004000
  sd t1, 0(t0)
  ld t0, 27*8(sp)
  ld t1, 26*8(sp)
  ld t2, 25*8(sp)
  call _tx_thread_context_save
  call _tx_timer_interrupt
  j _tx_thread_context_restore
"""

TX_MAIN = r"""#include <stdint.h>
#include "tx_api.h"

#define UART_BASE   0x10000000UL
#define SYSCON_BASE 0x00100000UL
#define CLINT_MTIME    (*(volatile uint64_t *)0x0200BFF8UL)
#define CLINT_MTIMECMP (*(volatile uint64_t *)0x02004000UL)

static void uart_puts(const char *s) {
    while (*s) {
        while ((*(volatile uint8_t *)(UART_BASE + 5) & 0x20) == 0) {}
        *(volatile uint8_t *)UART_BASE = (uint8_t)*s++;
    }
}

extern uint8_t _free_mem[];
static TX_THREAD th1, th2;
static TX_QUEUE q;
static TX_SEMAPHORE sem;
static uint8_t st1[4096], st2[4096];
static ULONG qbuf[16];

static void thread1_entry(ULONG arg) {
    (void)arg;
    for (ULONG i = 1; i <= 4; i++) {
        tx_queue_send(&q, &i, TX_WAIT_FOREVER);
        tx_thread_sleep(2);
    }
    tx_semaphore_put(&sem);
}

static void thread2_entry(ULONG arg) {
    (void)arg;
    ULONG sum = 0, v = 0;
    for (int i = 0; i < 4; i++) {
        tx_queue_receive(&q, &v, TX_WAIT_FOREVER);
        sum += v;
    }
    tx_semaphore_get(&sem, TX_WAIT_FOREVER);
    if (sum == 10) {
        uart_puts("THREADX_RTOS_PASS\n");
        *(volatile uint32_t *)SYSCON_BASE = 0x5555U;
    } else {
        uart_puts("THREADX_RTOS_FAIL\n");
        *(volatile uint32_t *)SYSCON_BASE = 0x13333U;
    }
    while (1) {}
}

void tx_application_define(void *first_unused_memory) {
    (void)first_unused_memory;
    tx_queue_create(&q, "q", TX_1_ULONG, qbuf, sizeof(qbuf));
    tx_semaphore_create(&sem, "sem", 0);
    tx_thread_create(&th1, "t1", thread1_entry, 0, st1, sizeof(st1), 1, 1, TX_NO_TIME_SLICE, TX_AUTO_START);
    tx_thread_create(&th2, "t2", thread2_entry, 0, st2, sizeof(st2), 1, 1, TX_NO_TIME_SLICE, TX_AUTO_START);

    CLINT_MTIMECMP = CLINT_MTIME + 10000ULL;
    __asm__ volatile("csrs mie, %0" :: "r"(1UL << 7));
    __asm__ volatile("csrs mstatus, %0" :: "r"(1UL << 3));
}

int main(void) {
    uart_puts("Booting Eclipse ThreadX...\n");
    tx_kernel_enter();
    return 0;
}
"""


def main() -> int:
    cache = pathlib.Path("/tmp/os-cache/threadx")
    if not (cache / ".git").exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--depth=1", "https://github.com/eclipse-threadx/threadx.git", str(cache)], check=True)

    work = ROOT / "build/threadx"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    (work / "link.ld").write_text(TX_LD, encoding="utf-8")
    (work / "start.S").write_text(TX_START, encoding="utf-8")
    (work / "main.c").write_text(TX_MAIN, encoding="utf-8")
    (work / "stdlib.h").write_text("#ifndef _S\n#define _S\n#include <stddef.h>\n#endif\n", encoding="utf-8")
    (work / "string.h").write_text("#ifndef _ST\n#define _ST\n#include <stddef.h>\nvoid *memset(void*,int,size_t);void *memcpy(void*,const void*,size_t);int memcmp(const void*,const void*,size_t);size_t strlen(const char*);\n#endif\n", encoding="utf-8")
    (work / "mini_libc.c").write_text("#include <stddef.h>\n#include <stdint.h>\nvoid *memset(void*s,int c,size_t n){uint8_t*p=s;while(n--)*p++=(uint8_t)c;return s;}\nvoid *memcpy(void*d,const void*s,size_t n){uint8_t*a=d;const uint8_t*b=s;while(n--)*a++=*b++;return d;}\nint memcmp(const void*a,const void*b,size_t n){const uint8_t*x=a,*y=b;while(n--){if(*x!=*y)return *x-*y;x++;y++;}return 0;}\nsize_t strlen(const char*s){size_t n=0;while(s[n])n++;return n;}\n", encoding="utf-8")

    port_dir = cache / "ports/risc-v64/gnu"
    common_c = sorted((cache / "common/src").glob("*.c"))
    port_files = sorted((port_dir / "src").glob("*.[cS]"))
    elf = work / "threadx.elf"
    subprocess.run([
        "riscv64-unknown-elf-gcc", "-march=rv64imac_zicsr", "-mabi=lp64",
        "-Os", "-ffreestanding", "-nostdlib", "-mcmodel=medany", "-Wl,-T," + str(work / "link.ld"),
        "-I", str(work), "-I", str(cache / "common/inc"),
        "-I", str(port_dir / "inc"),
        str(work / "start.S"), str(work / "mini_libc.c"), str(work / "main.c"),
        *[str(p) for p in common_c],
        *[str(p) for p in port_files],
        "-lgcc", "-o", str(elf),
    ], check=True)

    rc, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-m", "64M", "-nographic",
        "-bios", "none", "-kernel", str(elf),
    ], timeout=30)
    assert rc == 0 and "THREADX_RTOS_PASS" in out, f"ThreadX failed rc={rc}:\n{out}"
    print("[ThreadX] THREADX_RTOS_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
