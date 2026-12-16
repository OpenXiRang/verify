#!/usr/bin/env python3
"""Build real upstream FreeRTOS-Kernel (RV32IMAC) and run multi-task+queue+sem+tick test on QEMU virt."""
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty

FREERTOS_LD = r"""OUTPUT_ARCH("riscv")
ENTRY(_start)
SECTIONS {
  . = 0x80000000;
  .text : { *(.text.init) *(.text*) }
  .rodata : { *(.rodata*) }
  .data : { *(.data*) }
  .bss : { __bss_start = .; *(.bss*) *(COMMON) __bss_end = .; }
  . = ALIGN(16);
  __freertos_irq_stack_top = . + 0x4000;
  _stack_top = __freertos_irq_stack_top;
}
"""

FREERTOS_START = r""".section .text.init
.globl _start
_start:
  csrw mie, zero
  la sp, _stack_top
  la t0, freertos_risc_v_trap_handler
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

FREERTOS_CFG = r"""#ifndef FREERTOS_CONFIG_H
#define FREERTOS_CONFIG_H
#define configMTIME_BASE_ADDRESS    ( 0x0200BFF8UL )
#define configMTIMECMP_BASE_ADDRESS ( 0x02004000UL )
#define configUSE_PREEMPTION                    1
#define configUSE_TIME_SLICING                  1
#define configUSE_IDLE_HOOK                     0
#define configUSE_TICK_HOOK                     0
#define configCPU_CLOCK_HZ                      ( 10000000UL )
#define configTICK_RATE_HZ                      ( 1000UL )
#define configMAX_PRIORITIES                    ( 5 )
#define configMINIMAL_STACK_SIZE                ( 256 )
#define configTOTAL_HEAP_SIZE                   ( 64 * 1024 )
#define configMAX_TASK_NAME_LEN                 ( 16 )
#define configUSE_16_BIT_TICKS                  0
#define configIDLE_SHOULD_YIELD                 1
#define configUSE_MUTEXES                       1
#define configUSE_COUNTING_SEMAPHORES           1
#define configQUEUE_REGISTRY_SIZE               4
#define configSUPPORT_DYNAMIC_ALLOCATION        1
#define configSUPPORT_STATIC_ALLOCATION         0
#define configISR_STACK_SIZE_WORDS              512
#define INCLUDE_vTaskDelay                      1
#define INCLUDE_vTaskDelete                     1
#define configUSE_TIMERS                        1
#define configTIMER_TASK_PRIORITY               3
#define configTIMER_QUEUE_LENGTH                8
#define configTIMER_TASK_STACK_DEPTH            256
#define INCLUDE_xTaskGetSchedulerState          1
#endif
"""

MINI_STDLIB_H = r"""#ifndef _MINI_STDLIB_H
#define _MINI_STDLIB_H
#include <stddef.h>
#endif
"""

MINI_STRING_H = r"""#ifndef _MINI_STRING_H
#define _MINI_STRING_H
#include <stddef.h>
void *memset(void *s, int c, size_t n);
void *memcpy(void *dst, const void *src, size_t n);
int memcmp(const void *a, const void *b, size_t n);
size_t strlen(const char *s);
#endif
"""

MINI_LIBC_C = r"""#include <stddef.h>
#include <stdint.h>
void *memset(void *s, int c, size_t n) {
    uint8_t *p = (uint8_t *)s;
    while (n--) *p++ = (uint8_t)c;
    return s;
}
void *memcpy(void *dst, const void *src, size_t n) {
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    while (n--) *d++ = *s++;
    return dst;
}
int memcmp(const void *a, const void *b, size_t n) {
    const uint8_t *x = (const uint8_t *)a, *y = (const uint8_t *)b;
    while (n--) { if (*x != *y) return *x - *y; x++; y++; }
    return 0;
}
size_t strlen(const char *s) {
    size_t n = 0; while (s[n]) n++; return n;
}
"""

FREERTOS_MAIN = r"""#include <stdint.h>
#include "FreeRTOS.h"
#include "task.h"
#include "queue.h"
#include "semphr.h"
#include "timers.h"

#define UART_BASE   0x10000000UL
#define SYSCON_BASE 0x00100000UL
#define PLIC_BASE   0x0C000000UL

static void uart_puts(const char *s) {
    while (*s) {
        while ((*(volatile uint8_t *)(UART_BASE + 5) & 0x20) == 0) {}
        *(volatile uint8_t *)UART_BASE = (uint8_t)*s++;
    }
}

static QueueHandle_t q;
static QueueHandle_t irq_q;
static SemaphoreHandle_t sem;
static SemaphoreHandle_t pi_mtx;
static SemaphoreHandle_t pi_started;
static volatile uint32_t swtimer_hits = 0;
static volatile int pi_order = 0;

void freertos_risc_v_application_interrupt_handler(void) {
    uint32_t irq = *(volatile uint32_t *)(PLIC_BASE + 0x200004UL);
    BaseType_t hpw = pdFALSE;
    if (irq == 10U) {
        uint8_t ch = *(volatile uint8_t *)(UART_BASE + 0);
        *(volatile uint8_t *)(UART_BASE + 1) = 0x00;
        xQueueSendFromISR(irq_q, &ch, &hpw);
        *(volatile uint32_t *)(PLIC_BASE + 0x200004UL) = irq;
    }
    portYIELD_FROM_ISR(hpw);
}

static void sw_timer_cb(TimerHandle_t t) {
    (void)t;
    swtimer_hits++;
}

static void task_pi_low(void *arg) {
    (void)arg;
    xSemaphoreTake(pi_mtx, portMAX_DELAY);
    xSemaphoreGive(pi_started);
    vTaskDelay(5);
    pi_order = 1;
    xSemaphoreGive(pi_mtx);
    vTaskDelete(NULL);
}

static void task_pi_high(void *arg) {
    (void)arg;
    xSemaphoreTake(pi_started, portMAX_DELAY);
    xSemaphoreTake(pi_mtx, portMAX_DELAY);
    if (pi_order == 1) pi_order = 2;
    xSemaphoreGive(pi_mtx);
    vTaskDelete(NULL);
}

static void task_prod(void *arg) {
    (void)arg;
    for (uint32_t i = 1; i <= 5; i++) {
        xQueueSend(q, &i, portMAX_DELAY);
        vTaskDelay(2);
    }
    xSemaphoreGive(sem);
    vTaskDelete(NULL);
}

static void task_cons(void *arg) {
    (void)arg;
    uint32_t sum = 0;
    for (int i = 0; i < 5; i++) {
        uint32_t v = 0;
        if (xQueueReceive(q, &v, portMAX_DELAY) == pdPASS) sum += v;
    }
    xSemaphoreTake(sem, portMAX_DELAY);

    /* Trigger PLIC IRQ 10 UART16550 loopback ISR -> QueueFromISR */
    *(volatile uint32_t *)(PLIC_BASE + 10 * 4) = 2U;
    *(volatile uint32_t *)(PLIC_BASE + 0x002000UL) = (1U << 10);
    *(volatile uint32_t *)(PLIC_BASE + 0x200000UL) = 0U;
    __asm__ volatile("csrs mie, %0" :: "r"(1UL << 11));
    *(volatile uint8_t *)(UART_BASE + 4) = 0x10;
    *(volatile uint8_t *)(UART_BASE + 1) = 0x01;
    *(volatile uint8_t *)(UART_BASE + 0) = 0x4B;
    uint8_t rx = 0;
    BaseType_t got_irq = xQueueReceive(irq_q, &rx, pdMS_TO_TICKS(100));
    *(volatile uint8_t *)(UART_BASE + 4) = 0x00;

    /* Wait for SW timer & PI mutex */
    vTaskDelay(35);
    size_t h_before = xPortGetFreeHeapSize();
    void *ptrs[8];
    for (int i = 0; i < 8; i++) {
        ptrs[i] = pvPortMalloc(64U * (size_t)(i + 1));
    }
    for (int i = 7; i >= 0; i--) {
        vPortFree(ptrs[i]);
    }
    size_t h_after = xPortGetFreeHeapSize();

    if (got_irq == pdPASS && rx == 0x4B) uart_puts("FREERTOS_PLIC_ISR_QUEUE_PASS\n");
    if (pi_order == 2) uart_puts("FREERTOS_MUTEX_PI_PASS\n");
    if (swtimer_hits >= 3) uart_puts("FREERTOS_SWTIMER_PASS\n");
    if (h_before == h_after) uart_puts("FREERTOS_HEAP_STRESS_PASS\n");

    if (sum == 15 && got_irq == pdPASS && rx == 0x4B && pi_order == 2 && swtimer_hits >= 3 && h_before == h_after) {
        uart_puts("FREERTOS_RTOS_PASS\n");
        *(volatile uint32_t *)SYSCON_BASE = 0x5555U;
    } else {
        uart_puts("FREERTOS_RTOS_FAIL\n");
        *(volatile uint32_t *)SYSCON_BASE = 0x13333U;
    }
    while (1) {}
}

void vApplicationMallocFailedHook(void) {}
void vApplicationStackOverflowHook(TaskHandle_t t, char *n) { (void)t; (void)n; }

int main(void) {
    uart_puts("Booting FreeRTOS-Kernel...\n");
    q = xQueueCreate(8, sizeof(uint32_t));
    irq_q = xQueueCreate(4, sizeof(uint8_t));
    sem = xSemaphoreCreateBinary();
    pi_mtx = xSemaphoreCreateMutex();
    pi_started = xSemaphoreCreateBinary();
    TimerHandle_t tm = xTimerCreate("tm", pdMS_TO_TICKS(8), pdTRUE, NULL, sw_timer_cb);
    xTimerStart(tm, 0);
    xTaskCreate(task_pi_low, "pil", 256, NULL, 1, NULL);
    xTaskCreate(task_pi_high, "pih", 256, NULL, 4, NULL);
    xTaskCreate(task_prod, "prod", 512, NULL, 2, NULL);
    xTaskCreate(task_cons, "cons", 512, NULL, 2, NULL);
    vTaskStartScheduler();
    return 0;
}
"""

def main() -> int:
    cache = pathlib.Path("/tmp/os-cache/FreeRTOS-Kernel")
    if not (cache / ".git").exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--depth=1", "https://github.com/FreeRTOS/FreeRTOS-Kernel.git", str(cache)], check=True)

    work = ROOT / "build/freertos"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    (work / "FreeRTOSConfig.h").write_text(FREERTOS_CFG, encoding="utf-8")
    (work / "stdlib.h").write_text(MINI_STDLIB_H, encoding="utf-8")
    (work / "string.h").write_text(MINI_STRING_H, encoding="utf-8")
    (work / "mini_libc.c").write_text(MINI_LIBC_C, encoding="utf-8")
    (work / "link.ld").write_text(FREERTOS_LD, encoding="utf-8")
    (work / "start.S").write_text(FREERTOS_START, encoding="utf-8")
    (work / "main.c").write_text(FREERTOS_MAIN, encoding="utf-8")

    port_dir = cache / "portable/GCC/RISC-V"
    srcs = [
        str(work / "start.S"),
        str(work / "mini_libc.c"),
        str(work / "main.c"),
        str(cache / "tasks.c"),
        str(cache / "queue.c"),
        str(cache / "list.c"),
        str(cache / "timers.c"),
        str(cache / "portable/MemMang/heap_4.c"),
        str(port_dir / "port.c"),
        str(port_dir / "portASM.S"),
    ]
    elf = work / "freertos.elf"
    subprocess.run([
        "riscv64-unknown-elf-gcc", "-march=rv32imac_zicsr", "-mabi=ilp32",
        "-Os", "-ffreestanding", "-nostdlib", "-Wl,-T," + str(work / "link.ld"),
        "-I", str(work),
        "-I", str(cache / "include"),
        "-I", str(port_dir),
        "-I", str(port_dir / "chip_specific_extensions/RV32I_CLINT_no_extensions"),
        "-DportasmHANDLE_INTERRUPT=handle_interrupt",
        *srcs, "-lgcc", "-o", str(elf),
    ], check=True)

    rc, out = run_pty([
        "qemu-system-riscv32", "-M", "virt", "-m", "64M", "-nographic",
        "-bios", "none", "-kernel", str(elf),
    ], timeout=30)
    for tok in ("FREERTOS_PLIC_ISR_QUEUE_PASS", "FREERTOS_MUTEX_PI_PASS", "FREERTOS_SWTIMER_PASS", "FREERTOS_HEAP_STRESS_PASS", "FREERTOS_RTOS_PASS"):
        assert tok in out, f"Missing {tok} in FreeRTOS output:\n{out}"
    assert rc == 0, f"FreeRTOS failed rc={rc}:\n{out}"
    print("[FreeRTOS] FREERTOS_RTOS_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
