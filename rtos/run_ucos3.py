#!/usr/bin/env python3
"""Build real upstream uC/OS-III (Apache-2.0, RV32IMAC) and run task/sem/mutex/queue/tick test on QEMU virt."""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty

UCOS_LD = r"""OUTPUT_ARCH("riscv")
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

UCOS_START = r""".section .text.init
.globl _start
_start:
  csrw mie, zero
  la sp, _stack_top
  la t0, ucos_trap_entry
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

.section .text
.align 4
.globl ucos_trap_entry
ucos_trap_entry:
  addi sp, sp, -32 * 4
  sw ra,   0 * 4(sp)
  sw t0,   4 * 4(sp)
  sw t1,   5 * 4(sp)
  sw t2,   6 * 4(sp)
  sw s0,   7 * 4(sp)
  sw s1,   8 * 4(sp)
  sw a0,   9 * 4(sp)
  sw a1,  10 * 4(sp)
  sw a2,  11 * 4(sp)
  sw a3,  12 * 4(sp)
  sw a4,  13 * 4(sp)
  sw a5,  14 * 4(sp)
  sw a6,  15 * 4(sp)
  sw a7,  16 * 4(sp)
  sw s2,  17 * 4(sp)
  sw s3,  18 * 4(sp)
  sw s4,  19 * 4(sp)
  sw s5,  20 * 4(sp)
  sw s6,  21 * 4(sp)
  sw s7,  22 * 4(sp)
  sw s8,  23 * 4(sp)
  sw s9,  24 * 4(sp)
  sw s10, 25 * 4(sp)
  sw s11, 26 * 4(sp)
  sw t3,  27 * 4(sp)
  sw t4,  28 * 4(sp)
  sw t5,  29 * 4(sp)
  sw t6,  30 * 4(sp)
  csrr t0, mepc
  sw t0,  31 * 4(sp)

  csrr t0, mcause
  li t1, 0x80000003
  beq t0, t1, .sw_irq
  li t1, 0x80000007
  beq t0, t1, .tmr_irq
  j .trap_exit

.sw_irq:
  mv a2, sp
  j Software_IRQHandler

.tmr_irq:
  call ucos_tick_irq
  j .trap_exit

.trap_exit:
  lw t0,  31 * 4(sp)
  csrw mepc, t0
  lw ra,   0 * 4(sp)
  lw t0,   4 * 4(sp)
  lw t1,   5 * 4(sp)
  lw t2,   6 * 4(sp)
  lw s0,   7 * 4(sp)
  lw s1,   8 * 4(sp)
  lw a0,   9 * 4(sp)
  lw a1,  10 * 4(sp)
  lw a2,  11 * 4(sp)
  lw a3,  12 * 4(sp)
  lw a4,  13 * 4(sp)
  lw a5,  14 * 4(sp)
  lw a6,  15 * 4(sp)
  lw a7,  16 * 4(sp)
  lw s2,  17 * 4(sp)
  lw s3,  18 * 4(sp)
  lw s4,  19 * 4(sp)
  lw s5,  20 * 4(sp)
  lw s6,  21 * 4(sp)
  lw s7,  22 * 4(sp)
  lw s8,  23 * 4(sp)
  lw s9,  24 * 4(sp)
  lw s10, 25 * 4(sp)
  lw s11, 26 * 4(sp)
  lw t3,  27 * 4(sp)
  lw t4,  28 * 4(sp)
  lw t5,  29 * 4(sp)
  lw t6,  30 * 4(sp)
  addi sp, sp, 32 * 4
  mret
"""

CPU_CFG_H = r"""#ifndef CPU_CFG_MODULE_PRESENT
#define CPU_CFG_MODULE_PRESENT
#define CPU_CFG_NAME_EN             DEF_DISABLED
#define CPU_CFG_NAME_SIZE           16u
#define CPU_CFG_TS_32_EN            DEF_DISABLED
#define CPU_CFG_TS_64_EN            DEF_DISABLED
#define CPU_CFG_TS_TMR_SIZE         CPU_WORD_SIZE_32
#define CPU_CFG_INT_DIS_MEAS_EN     DEF_DISABLED
#define CPU_CFG_INT_DIS_MEAS_OVRHD_NBR 1u
#define CPU_CFG_LEAD_ZEROS_ASM_PRESENT DEF_DISABLED
#endif
"""

LIB_CFG_H = r"""#ifndef LIB_CFG_MODULE_PRESENT
#define LIB_CFG_MODULE_PRESENT
#define LIB_MEM_CFG_ARG_CHK_EXT_EN      DEF_DISABLED
#define LIB_MEM_CFG_OPTIMIZE_ASM_EN     DEF_DISABLED
#define LIB_MEM_CFG_ALLOC_EN            DEF_DISABLED
#define LIB_MEM_CFG_HEAP_SIZE           0u
#define LIB_STR_CFG_FP_EN               DEF_DISABLED
#endif
"""

OS_CFG_H = r"""#ifndef OS_CFG_H
#define OS_CFG_H
#define OS_CFG_APP_HOOKS_EN             0u
#define OS_CFG_ARG_CHK_EN               1u
#define OS_CFG_CALLED_FROM_ISR_CHK_EN   1u
#define OS_CFG_DBG_EN                   0u
#define OS_CFG_DYN_TICK_EN              0u
#define OS_CFG_INVALID_OS_CALLS_CHK_EN  0u
#define OS_CFG_OBJ_TYPE_CHK_EN          1u
#define OS_CFG_OBJ_CREATED_CHK_EN       0u
#define OS_CFG_TS_EN                    0u
#define OS_CFG_PEND_MULTI_EN            0u
#define OS_CFG_PRIO_MAX                 16u
#define OS_CFG_SCHED_LOCK_TIME_MEAS_EN  0u
#define OS_CFG_SCHED_ROUND_ROBIN_EN     1u
#define OS_CFG_STK_SIZE_MIN             64u
#define OS_CFG_FLAG_EN                  0u
#define OS_CFG_FLAG_DEL_EN              0u
#define OS_CFG_FLAG_MODE_CLR_EN         0u
#define OS_CFG_FLAG_PEND_ABORT_EN       0u
#define OS_CFG_MEM_EN                   0u
#define OS_CFG_MUTEX_EN                 1u
#define OS_CFG_MUTEX_DEL_EN             0u
#define OS_CFG_MUTEX_PEND_ABORT_EN      0u
#define OS_CFG_Q_EN                     1u
#define OS_CFG_Q_DEL_EN                 0u
#define OS_CFG_Q_FLUSH_EN               0u
#define OS_CFG_Q_PEND_ABORT_EN          0u
#define OS_CFG_SEM_EN                   1u
#define OS_CFG_SEM_DEL_EN               0u
#define OS_CFG_SEM_PEND_ABORT_EN        0u
#define OS_CFG_SEM_SET_EN               0u
#define OS_CFG_STAT_TASK_EN             0u
#define OS_CFG_STAT_TASK_STK_CHK_EN     0u
#define OS_CFG_TASK_CHANGE_PRIO_EN      0u
#define OS_CFG_TASK_DEL_EN              0u
#define OS_CFG_TASK_Q_EN                0u
#define OS_CFG_TASK_Q_PEND_ABORT_EN     0u
#define OS_CFG_TASK_REG_TBL_SIZE        1u
#define OS_CFG_TASK_PROFILE_EN          0u
#define OS_CFG_TASK_SEM_PEND_ABORT_EN   0u
#define OS_CFG_TASK_STK_REDZONE_EN      0u
#define OS_CFG_TASK_SUSPEND_EN          0u
#define OS_CFG_TASK_TICK_EN             1u
#define OS_CFG_TICK_EN                  1u
#define OS_CFG_TIME_DLY_HMSM_EN         0u
#define OS_CFG_TIME_DLY_RESUME_EN       0u
#define OS_CFG_TMR_EN                   0u
#define OS_CFG_TRACE_EN                 0u
#define OS_CFG_TRACE_API_ENTER_EN       0u
#define OS_CFG_TRACE_API_EXIT_EN        0u
#define OS_CFG_ISR_POST_DEFERRED_EN     0u
#define OS_CFG_TLS_TBL_SIZE             0u
#endif
"""

OS_CFG_APP_H = r"""#ifndef OS_CFG_APP_H
#define OS_CFG_APP_H
#define OS_CFG_MSG_POOL_SIZE            16u
#define OS_CFG_ISR_STK_SIZE             256u
#define OS_CFG_TASK_STK_LIMIT_PCT_EMPTY 10u
#define OS_CFG_IDLE_TASK_STK_SIZE       256u
#define OS_CFG_INT_Q_SIZE               8u
#define OS_CFG_INT_Q_TASK_STK_SIZE      256u
#define OS_CFG_STAT_TASK_PRIO           14u
#define OS_CFG_STAT_TASK_RATE_HZ        10u
#define OS_CFG_STAT_TASK_STK_SIZE       256u
#define OS_CFG_TICK_RATE_HZ             1000u
#define OS_CFG_TICK_TASK_PRIO           2u
#define OS_CFG_TICK_TASK_STK_SIZE       256u
#define OS_CFG_TICK_WHEEL_SIZE          17u
#define OS_CFG_TMR_TASK_PRIO            11u
#define OS_CFG_TMR_TASK_RATE_HZ         10u
#define OS_CFG_TMR_TASK_STK_SIZE        256u
#define OS_CFG_TMR_WHEEL_SIZE           17u
#endif
"""

MAIN_C = r"""#include <stddef.h>
#include <stdint.h>
#include "os.h"

#define UART0       ((volatile uint8_t *)0x10000000UL)
#define CLINT_MTIME ((volatile uint64_t *)0x0200BFF8UL)
#define CLINT_CMP   ((volatile uint64_t *)0x02004000UL)
#define TICK_CYCLES 10000ULL

static void putc_u(char c) { *UART0 = (uint8_t)c; }
static void puts_u(const char *s) { while (*s) putc_u(*s++); }

static void arm_tick(void) {
    uint64_t now = *CLINT_MTIME;
    *CLINT_CMP = now + TICK_CYCLES;
}

void CPU_TS_TmrInit(void) {}
CPU_TS_TMR CPU_TS_TmrRd(void) { return (CPU_TS_TMR)(*CLINT_MTIME); }
CPU_INT32U CPU_CntLeadZeros(CPU_DATA val) { return val ? (CPU_INT32U)__builtin_clz((unsigned int)val) : 32u; }
void CPU_IntDisMeasInit(void);
void ucos_tick_irq(void) {
    CPU_SR_ALLOC();
    CPU_CRITICAL_ENTER();
    OSIntEnter();
    CPU_CRITICAL_EXIT();
    arm_tick();
    OSTimeTick();
    OSIntExit();
}

static OS_TCB tcb_a, tcb_b;
static CPU_STK stk_a[512], stk_b[512];
static OS_SEM g_sem;
static OS_MUTEX g_mtx;
static OS_Q g_q;
static volatile uint32_t g_shared = 0;
static volatile uint32_t g_done_b = 0;

static void task_b(void *p_arg) {
    OS_ERR err;
    (void)p_arg;
    OS_MSG_SIZE sz = 0;
    void *msg = OSQPend(&g_q, 0, OS_OPT_PEND_BLOCKING, &sz, NULL, &err);
    if (err == OS_ERR_NONE && (uintptr_t)msg == 0xCAFEu) {
        OSMutexPend(&g_mtx, 0, OS_OPT_PEND_BLOCKING, NULL, &err);
        g_shared += 17;
        OSMutexPost(&g_mtx, OS_OPT_POST_NONE, &err);
        g_done_b = 1;
        OSSemPost(&g_sem, OS_OPT_POST_1, &err);
    }
    while (1) { OSTimeDly(50, OS_OPT_TIME_DLY, &err); }
}

static void task_a(void *p_arg) {
    OS_ERR err;
    (void)p_arg;
    arm_tick();
    __asm__ volatile("li t0, 0x88; csrrs zero, mie, t0" ::: "t0");

    OSTimeDly(3, OS_OPT_TIME_DLY, &err);
    OSMutexPend(&g_mtx, 0, OS_OPT_PEND_BLOCKING, NULL, &err);
    g_shared += 25;
    OSMutexPost(&g_mtx, OS_OPT_POST_NONE, &err);

    OSQPost(&g_q, (void *)(uintptr_t)0xCAFEu, sizeof(void *), OS_OPT_POST_FIFO, &err);
    OSSemPend(&g_sem, 0, OS_OPT_PEND_BLOCKING, NULL, &err);

    if (err == OS_ERR_NONE && g_done_b == 1 && g_shared == 42) {
        puts_u("UCOS3_RTOS_PASS\n");
    } else {
        puts_u("UCOS3_RTOS_FAIL\n");
    }
    while (1) { __asm__ volatile("wfi"); }
}

int main(void) {
    OS_ERR err;
    OSInit(&err);
    OSSemCreate(&g_sem, "sem", 0, &err);
    OSMutexCreate(&g_mtx, "mtx", &err);
    OSQCreate(&g_q, "q", 4, &err);
    OSTaskCreate(&tcb_a, "task_a", task_a, NULL, 5, stk_a, 32, 512, 0, 0, NULL, OS_OPT_TASK_NONE, &err);
    OSTaskCreate(&tcb_b, "task_b", task_b, NULL, 4, stk_b, 32, 512, 0, 0, NULL, OS_OPT_TASK_NONE, &err);
    OSStart(&err);
    while (1) {}
    return 0;
}
"""


def clone_shallow(url: str, dst: pathlib.Path) -> None:
    if (dst / ".git").exists():
        return
    shutil.rmtree(dst, ignore_errors=True)
    subprocess.run(["git", "clone", "--depth=1", url, str(dst)], check=True)


def main() -> int:
    cache_root = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
    cache = cache_root / "ucos3"
    cache.mkdir(parents=True, exist_ok=True)
    u_os = cache / "uC-OS3"
    u_cpu = cache / "uC-CPU"
    u_lib = cache / "uC-LIB"
    clone_shallow("https://github.com/weston-embedded/uC-OS3.git", u_os)
    clone_shallow("https://github.com/weston-embedded/uC-CPU.git", u_cpu)
    clone_shallow("https://github.com/weston-embedded/uC-LIB.git", u_lib)

    work = ROOT / "build/ucos3"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    (work / "linker.ld").write_text(UCOS_LD, encoding="utf-8", newline="\n")
    (work / "start.S").write_text(UCOS_START, encoding="utf-8", newline="\n")
    (work / "cpu_cfg.h").write_text(CPU_CFG_H, encoding="utf-8", newline="\n")
    (work / "lib_cfg.h").write_text(LIB_CFG_H, encoding="utf-8", newline="\n")
    (work / "os_cfg.h").write_text(OS_CFG_H, encoding="utf-8", newline="\n")
    (work / "os_cfg_app.h").write_text(OS_CFG_APP_H, encoding="utf-8", newline="\n")
    (work / "main.c").write_text(MAIN_C, encoding="utf-8", newline="\n")

    # Patch HiFive1 PRCI MSIP base (0x44000000) -> QEMU virt CLINT MSIP (0x02000000) in a build copy
    port_dir = u_os / "Ports/RISC-V/RV32/GCC"
    os_cpu_a = (port_dir / "os_cpu_a.S").read_text(encoding="utf-8").replace("0x44000000", "0x02000000")
    (work / "os_cpu_a.S").write_text(os_cpu_a, encoding="utf-8", newline="\n")

    srcs = [
        work / "start.S",
        work / "os_cpu_a.S",
        port_dir / "os_cpu_c.c",
        u_cpu / "cpu_core.c",
        u_cpu / "RISC-V/GCC/cpu_a.S",
        u_lib / "lib_ascii.c",
        u_lib / "lib_mem.c",
        u_lib / "lib_str.c",
        work / "main.c",
    ]
    for fn in (
        "os_core.c", "os_cfg_app.c", "os_mutex.c", "os_msg.c", "os_prio.c",
        "os_q.c", "os_sem.c", "os_task.c", "os_tick.c", "os_time.c", "os_var.c",
    ):
        srcs.append(u_os / "Source" / fn)

    incs = [
        f"-I{work}",
        f"-I{u_os / 'Source'}",
        f"-I{port_dir}",
        f"-I{u_cpu}",
        f"-I{u_cpu / 'RISC-V/GCC'}",
        f"-I{u_lib}",
    ]
    elf = work / "ucos3.elf"
    gcc = shutil.which("riscv64-unknown-elf-gcc")
    assert gcc, "riscv64-unknown-elf-gcc not found"
    subprocess.run([
        gcc, "-march=rv32imac_zicsr", "-mabi=ilp32", "-O2", "-ffreestanding",
        "-nostdlib", "-nostartfiles", "-fno-builtin",
        *incs, "-T", str(work / "linker.ld"),
        *[str(s) for s in srcs], "-lgcc", "-o", str(elf),
    ], check=True)

    def interact(fd: int, data: bytes, st: dict) -> bool:
        return b"UCOS3_RTOS_PASS" in data

    _, out = run_pty(
        ["qemu-system-riscv32", "-M", "virt", "-nographic", "-bios", "none", "-kernel", str(elf)],
        timeout=30, interact=interact,
    )
    assert "UCOS3_RTOS_PASS" in out, f"uC/OS-III failed:\n{out}"
    print("[uC/OS-III] UCOS3_RTOS_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
