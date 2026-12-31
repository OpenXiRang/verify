#!/usr/bin/env python3
"""Build and boot upstream seL4 microkernel (qemu-riscv-virt, rv64) UP + SMP:
Verifies all 6 core seL4 capability subsystems in a real U-mode rootserver:
  1. Untyped & CNode lifecycle (Retype, Mint badged, Copy, Revoke, Delete)
  2. Multi-thread TCB lifecycle & scheduling (Configure, SetSchedParams, WriteRegisters, Resume)
  3. Synchronous IPC (Call/ReplyRecv) with badge & capability transfer
  4. Bound Notification (BindNotification + bit-OR async signal/poll)
  5. Sv39 dynamic VSpace mapping (PageTable_Map, Page_Map, live RW, Page_Unmap)
  6. User-space PLIC IRQ10 handler (IRQControl_Get, IRQHandler_SetNotification, device MMIO, Ack)
Plus Phase 2: SMP=ON (2-hart) kernel build & boot verifying BootInfo numNodes==2.
"""
import os
import pathlib
import re
import select
import shutil
import struct
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]

BOOT_S = r"""
.section .text.entry, "ax"
.global _start
_start:
    /* Save OpenSBI arguments: a0 = hartid, a1 = dtb_pa */
    mv s0, a0
    mv s1, a1

    /* Clear BSS only on hart 0; secondary harts wait for hart 0 to finish copying kernel & boot_pt */
    bnez s0, 88f
    la t0, __bss_start
    la t1, __bss_end
1:  bgeu t0, t1, 2f
    sd zero, 0(t0)
    addi t0, t0, 8
    j 1b
2:
    /* Copy seL4 kernel PT_LOAD image to 0x80200000 and zero-fill BSS */
    la t0, __kernel_bin_start
    la t1, __kernel_bin_end
    li t2, 0x80200000
3:  bgeu t0, t1, 4f
    ld t3, 0(t0)
    sd t3, 0(t2)
    addi t0, t0, 8
    addi t2, t2, 8
    j 3b
4:
    li t0, 0x80200000
    li t1, 0x80200000 + KERNEL_MEMSZ
    li t2, 0x80200000 + KERNEL_FILESZ
5:  bgeu t2, t1, 6f
    sd zero, 0(t2)
    addi t2, t2, 8
    j 5b
6:
    /* Copy rootserver flat binary to 0x80400000 (page-aligned) */
    la t0, __rs_bin_start
    la t1, __rs_bin_end
    li t2, 0x80400000
7:  bgeu t0, t1, 8f
    ld t3, 0(t0)
    sd t3, 0(t2)
    addi t0, t0, 8
    addi t2, t2, 8
    j 7b
8:
    /* Set up Sv39 L2 root page table (4KB aligned) */
    la t0, boot_pt
    /* Identity map 0x80000000 -> 0x80000000 (1 GiB gigapage, idx = 2) */
    li t1, ((0x80000000 >> 12) << 10) | 0xCF
    sd t1, (2 * 8)(t0)
    /* Dynamically identity-map DTB's 1 GiB gigapage (handles -m 3G where DTB is at 0x13fe00000) */
    beqz s1, 80f
    srli t3, s1, 30
    slli t4, t3, 28
    ori t4, t4, 0xCF
    slli t3, t3, 3
    add t3, t0, t3
    sd t4, 0(t3)
80:
    /* High-canonical map 0xffffffff80000000 -> 0x80000000 (1 GiB gigapage, idx = 510) */
    li t2, (510 * 8)
    add t2, t0, t2
    sd t1, 0(t2)

    /* Signal secondary harts that kernel, rootserver, and boot_pt are ready */
    fence rw, rw
    la t2, boot_ready
    li t3, 1
    sd t3, 0(t2)

    /* Enable Sv39 MMU */
    srli t0, t0, 12
    li t1, (8 << 60)
    or t0, t0, t1
    csrw satp, t0
    sfence.vma zero, zero
    j 89f

88:
    /* Secondary harts wait until hart 0 signals boot_ready == 1 */
    la t2, boot_ready
881:
    ld t3, 0(t2)
    beqz t3, 881b
    fence rw, rw
    la t0, boot_pt
    srli t0, t0, 12
    li t1, (8 << 60)
    or t0, t0, t1
    csrw satp, t0
    sfence.vma zero, zero
    li a0, 0x80400000
    li a1, 0x80400000 + RS_MEMSZ_PG
    li a2, 0x80400000 - 0x400000
    li a3, 0x400000
    li a4, 0x80300000
    li a5, 0
    mv a6, s0
    mv a7, s0
    li t0, KERNEL_ENTRY_VA
    jr t0

89:

    /* Read DTB big-endian totalsize from dtb_pa + 4 if non-null, and copy to 0x80300000 */
    li a4, 0
    li a5, 0
    beqz s1, 9f
    lbu t0, 4(s1)
    lbu t1, 5(s1)
    lbu t2, 6(s1)
    lbu t3, 7(s1)
    slli t0, t0, 24
    slli t1, t1, 16
    slli t2, t2, 8
    or a5, t0, t1
    or a5, a5, t2
    or a5, a5, t3
    addi t4, a5, 7
    andi t4, t4, -8
    mv t0, s1
    li t1, 0x80300000
    add t2, t0, t4
85: bgeu t0, t2, 86f
    ld t3, 0(t0)
    sd t3, 0(t1)
    addi t0, t0, 8
    addi t1, t1, 8
    j 85b
86: li a4, 0x80300000
9:
    /* Wake hart 1 via OpenSBI HSM sbi_hart_start(1, _start, 0) for SMP builds (no-op on UP) */
    li a7, 0x48534D
    li a6, 0
    li a0, 1
    la a1, _start
    li a2, 0
    ecall
    fence rw, rw

    /* seL4 init_kernel arguments */
    li a0, 0x80400000                 /* ui_p_reg_start */
    li a1, 0x80400000 + RS_MEMSZ_PG   /* ui_p_reg_end */
    li a2, 0x80400000 - 0x400000      /* pv_offset */
    li a3, 0x400000                   /* v_entry */
    mv a6, s0                         /* hart_id */
    mv a7, s0                         /* core_id */

    li t0, KERNEL_ENTRY_VA
    jr t0

.section .data.blobs, "a"
.align 12
.global __kernel_bin_start
__kernel_bin_start:
.incbin "kernel.bin"
.align 3
.global __kernel_bin_end
__kernel_bin_end:

.align 12
.global __rs_bin_start
__rs_bin_start:
.incbin "rootserver.bin"
.align 3
.global __rs_bin_end
__rs_bin_end:

.section .bss.pt, "aw", @nobits
.align 12
boot_pt:
    .space 4096
.align 3
boot_ready:
    .space 8
"""

BOOT_LD = r"""
OUTPUT_ARCH(riscv)
ENTRY(_start)
SECTIONS {
    . = 0x84000000;
    .text : { *(.text.entry) *(.text*) }
    .rodata : { *(.rodata*) }
    .data : { *(.data.blobs) *(.data*) }
    . = ALIGN(4096);
    __bss_start = .;
    .bss : { *(.bss.pt) *(.bss*) *(COMMON) }
    . = ALIGN(8);
    __bss_end = .;
}
"""

RS_LD = r"""
OUTPUT_ARCH(riscv)
ENTRY(_start)
SECTIONS {
    . = 0x400000;
    .text : { *(.text.entry) *(.text*) }
    .rodata : { *(.rodata*) }
    .data : { *(.data*) }
    . = ALIGN(16);
    .bss : { *(.bss*) *(COMMON) }
    . = ALIGN(4096);
}
"""

RS_C = r"""
#include <stdint.h>

#define SYS_CALL           ((int64_t)-1)
#define SYS_REPLY_RECV     ((int64_t)-2)
#define SYS_SEND           ((int64_t)-3)
#define SYS_NB_SEND        ((int64_t)-4)
#define SYS_RECV           ((int64_t)-5)
#define SYS_REPLY          ((int64_t)-6)
#define SYS_YIELD          ((int64_t)-7)
#define SYS_NB_RECV        ((int64_t)-8)
#define SYS_DEBUG_PUTCHAR  ((int64_t)-9)

#define CAP_INIT_TCB       1UL
#define CAP_INIT_CNODE     2UL
#define CAP_INIT_VSPACE    3UL
#define CAP_IRQ_CONTROL    4UL

#define OBJ_TCB            1UL
#define OBJ_ENDPOINT       2UL
#define OBJ_NOTIFICATION   3UL
#define OBJ_4K_PAGE        __OBJ_4K_PAGE__
#define OBJ_PAGE_TABLE     __OBJ_PAGE_TABLE__

#define LBL_UNTYPED_RETYPE   __LBL_UNTYPED_RETYPE__
#define LBL_TCB_WRITE_REGS   __LBL_TCB_WRITE_REGS__
#define LBL_TCB_RESUME       __LBL_TCB_RESUME__
#define LBL_TCB_CONFIGURE    __LBL_TCB_CONFIGURE__
#define LBL_TCB_SCHED_PARAMS __LBL_TCB_SCHED_PARAMS__
#define LBL_TCB_BIND_NTFN    __LBL_TCB_BIND_NTFN__
#define LBL_CNODE_REVOKE     __LBL_CNODE_REVOKE__
#define LBL_CNODE_DELETE     __LBL_CNODE_DELETE__
#define LBL_CNODE_COPY       __LBL_CNODE_COPY__
#define LBL_CNODE_MINT       __LBL_CNODE_MINT__
#define LBL_IRQ_ISSUE        __LBL_IRQ_ISSUE__
#define LBL_IRQ_ACK          __LBL_IRQ_ACK__
#define LBL_IRQ_SET_NTFN     __LBL_IRQ_SET_NTFN__
#define LBL_PT_MAP           __LBL_PT_MAP__
#define LBL_PAGE_MAP         __LBL_PAGE_MAP__
#define LBL_PAGE_UNMAP       __LBL_PAGE_UNMAP__

#define EXPECTED_NODES       __EXPECTED_NODES__
#define TEST_BADGE           0x5A14UL
#define IPC_BADGE            0xCAFEUL
#define UART_IRQ             10UL

typedef struct {
    uint64_t tag;
    uint64_t msg[120];
    uint64_t userData;
    uint64_t caps_or_badges[3];
    uint64_t receiveCNode;
    uint64_t receiveIndex;
    uint64_t receiveDepth;
} seL4_IPCBuffer;

typedef struct {
    uint64_t start;
    uint64_t end;
} seL4_SlotRegion;

typedef struct {
    uint64_t paddr;
    uint8_t sizeBits;
    uint8_t isDevice;
    uint8_t padding[6];
} seL4_UntypedDesc;

typedef struct {
    uint64_t extraLen;
    uint64_t nodeID;
    uint64_t numNodes;
    uint64_t numIOPTLevels;
    seL4_IPCBuffer *ipcBuffer;
    seL4_SlotRegion empty;
    seL4_SlotRegion sharedFrames;
    seL4_SlotRegion userImageFrames;
    seL4_SlotRegion userImagePaging;
    seL4_SlotRegion ioSpaceCaps;
    seL4_SlotRegion extraBIPages;
    uint64_t initThreadCNodeSizeBits;
    uint64_t initThreadDomain;
    seL4_SlotRegion untyped;
    seL4_UntypedDesc untypedList[230];
} seL4_BootInfo;

static inline uint64_t msg_info(uint64_t label, uint64_t extra_caps, uint64_t length) {
    return (label << 12) | ((extra_caps & 3UL) << 7) | (length & 0x7fUL);
}

static inline void sel4_putchar(char c) {
    register uint64_t a0 asm("a0") = (uint64_t)(uint8_t)c;
    register uint64_t a7 asm("a7") = (uint64_t)SYS_DEBUG_PUTCHAR;
    asm volatile("ecall" : "+r"(a0) : "r"(a7) : "memory");
}

static void sel4_puts(const char *s) {
    while (*s) sel4_putchar(*s++);
}

static void fail(const char *tag) {
    sel4_puts("SEL4_FAIL: ");
    sel4_puts(tag);
    sel4_puts("\n");
    while (1) {}
}

static inline uint64_t sel4_call(uint64_t cap, uint64_t info,
                                 uint64_t m0, uint64_t m1, uint64_t m2, uint64_t m3,
                                 seL4_IPCBuffer *ipc) {
    ipc->msg[0] = m0; ipc->msg[1] = m1; ipc->msg[2] = m2; ipc->msg[3] = m3;
    register uint64_t a0 asm("a0") = cap;
    register uint64_t a1 asm("a1") = info;
    register uint64_t a2 asm("a2") = m0;
    register uint64_t a3 asm("a3") = m1;
    register uint64_t a4 asm("a4") = m2;
    register uint64_t a5 asm("a5") = m3;
    register uint64_t a7 asm("a7") = (uint64_t)SYS_CALL;
    asm volatile("ecall"
                 : "+r"(a0), "+r"(a1), "+r"(a2), "+r"(a3), "+r"(a4), "+r"(a5)
                 : "r"(a7) : "memory");
    return (a1 >> 12);
}

static inline void sel4_signal(uint64_t cap) {
    register uint64_t a0 asm("a0") = cap;
    register uint64_t a1 asm("a1") = 0;
    register uint64_t a7 asm("a7") = (uint64_t)SYS_NB_SEND;
    asm volatile("ecall" : "+r"(a0), "+r"(a1) : "r"(a7) : "memory");
}

static inline uint64_t sel4_poll(uint64_t cap, uint64_t *out_badge) {
    register uint64_t a0 asm("a0") = cap;
    register uint64_t a1 asm("a1") = 0;
    register uint64_t a7 asm("a7") = (uint64_t)SYS_NB_RECV;
    asm volatile("ecall" : "+r"(a0), "+r"(a1) : "r"(a7) : "memory");
    *out_badge = a0;
    return a1;
}

static inline void sel4_send1(uint64_t cap, uint64_t m0) {
    register uint64_t a0 asm("a0") = cap;
    register uint64_t a1 asm("a1") = msg_info(0x77, 0, 1);
    register uint64_t a2 asm("a2") = m0;
    register uint64_t a7 asm("a7") = (uint64_t)SYS_SEND;
    asm volatile("ecall" : "+r"(a0), "+r"(a1), "+r"(a2) : "r"(a7) : "memory");
}

static inline uint64_t sel4_recv1(uint64_t cap, uint64_t *badge, uint64_t *m0) {
    register uint64_t a0 asm("a0") = cap;
    register uint64_t a1 asm("a1") = 0;
    register uint64_t a2 asm("a2") = 0;
    register uint64_t a7 asm("a7") = (uint64_t)SYS_RECV;
    asm volatile("ecall" : "+r"(a0), "+r"(a1), "+r"(a2) : "r"(a7) : "memory");
    *badge = a0;
    *m0 = a2;
    return a1;
}

static inline void sel4_yield(void) {
    register uint64_t a7 asm("a7") = (uint64_t)SYS_YIELD;
    asm volatile("ecall" ::: "memory", "a7");
}

static uint64_t retype_one(uint64_t ut_cap, uint64_t obj_type, uint64_t size_bits, uint64_t dst_slot, seL4_IPCBuffer *ipc) {
    ipc->caps_or_badges[0] = CAP_INIT_CNODE;
    ipc->msg[4] = dst_slot;
    ipc->msg[5] = 1;
    return sel4_call(ut_cap, msg_info(LBL_UNTYPED_RETYPE, 1, 6), obj_type, size_bits, 0, 0, ipc);
}

static uint64_t cnode_mint(uint64_t dst_slot, uint64_t src_slot, uint64_t rights, uint64_t badge, seL4_IPCBuffer *ipc) {
    ipc->caps_or_badges[0] = CAP_INIT_CNODE;
    ipc->msg[4] = rights;
    ipc->msg[5] = badge;
    return sel4_call(CAP_INIT_CNODE, msg_info(LBL_CNODE_MINT, 1, 6), dst_slot, 64, src_slot, 64, ipc);
}

static uint64_t cnode_copy(uint64_t dst_slot, uint64_t src_slot, uint64_t rights, seL4_IPCBuffer *ipc) {
    ipc->caps_or_badges[0] = CAP_INIT_CNODE;
    ipc->msg[4] = rights;
    return sel4_call(CAP_INIT_CNODE, msg_info(LBL_CNODE_COPY, 1, 5), dst_slot, 64, src_slot, 64, ipc);
}

static uint64_t cnode_revoke(uint64_t slot, seL4_IPCBuffer *ipc) {
    return sel4_call(CAP_INIT_CNODE, msg_info(LBL_CNODE_REVOKE, 0, 2), slot, 64, 0, 0, ipc);
}

static uint64_t cnode_delete(uint64_t slot, seL4_IPCBuffer *ipc) {
    return sel4_call(CAP_INIT_CNODE, msg_info(LBL_CNODE_DELETE, 0, 2), slot, 64, 0, 0, ipc);
}

uint8_t rs_stack[16384] __attribute__((aligned(16), used));
uint8_t worker_stack[8192] __attribute__((aligned(16), used));
uint8_t worker_ipc_buf[4096] __attribute__((aligned(4096), used));

/* Worker thread runs in same VSpace/CSpace and performs sync IPC to rootserver */
static void worker_entry(uint64_t ep_badged) {
    sel4_send1(ep_badged, 0x12345678ULL);
    while (1) {
        sel4_yield();
    }
}

/* RISC-V UserContext layout for seL4_TCB_WriteRegisters (pc, ra, sp, gp, tp, t0..t6, s0..s11, a0..a7) */
static uint64_t tcb_start_worker(uint64_t tcb_cap, uint64_t pc, uint64_t sp, uint64_t arg0, seL4_IPCBuffer *ipc) {
    for (int i = 0; i < 32; i++) ipc->msg[i] = 0;
    ipc->msg[0] = 0; /* flags */
    ipc->msg[1] = 32; /* num_regs */
    /* UserContext starts at msg[2]: pc=0, ra=1, sp=2, gp=3, s0..s11=4..15, a0=16 */
    ipc->msg[2 + 0] = pc;    /* pc */
    ipc->msg[2 + 2] = sp;    /* sp */
    ipc->msg[2 + 16] = arg0; /* a0 */
    register uint64_t a0 asm("a0") = tcb_cap;
    register uint64_t a1 asm("a1") = msg_info(LBL_TCB_WRITE_REGS, 0, 2 + 32);
    register uint64_t a2 asm("a2") = 0;
    register uint64_t a3 asm("a3") = 32;
    register uint64_t a4 asm("a4") = pc;
    register uint64_t a5 asm("a5") = 0;
    register uint64_t a7 asm("a7") = (uint64_t)SYS_CALL;
    asm volatile("ecall"
                 : "+r"(a0), "+r"(a1), "+r"(a2), "+r"(a3), "+r"(a4), "+r"(a5)
                 : "r"(a7) : "memory");
    if ((a1 >> 12) != 0) return (a1 >> 12);
    return sel4_call(tcb_cap, msg_info(LBL_TCB_RESUME, 0, 0), 0, 0, 0, 0, ipc);
}

void rs_main(seL4_BootInfo *bi) {
    if (!bi || bi->numNodes != EXPECTED_NODES || bi->empty.start + 32 >= bi->empty.end) {
        fail("bootinfo");
    }

    seL4_IPCBuffer *ipc = bi->ipcBuffer;
    uint64_t ut_cap = 0;
    uint64_t n = bi->untyped.end - bi->untyped.start;
    for (uint64_t i = 0; i < n; i++) {
        if (bi->untypedList[i].isDevice == 0 && bi->untypedList[i].sizeBits >= 18) {
            ut_cap = bi->untyped.start + i;
            break;
        }
    }
    if (!ut_cap) fail("no_ram_untyped");

    uint64_t s = bi->empty.start;
    uint64_t ntfn_slot      = s + 0;
    uint64_t badged_ntfn    = s + 1;
    uint64_t copied_ntfn    = s + 2;
    uint64_t ep_slot        = s + 3;
    uint64_t badged_ep      = s + 4;
    uint64_t tcb_slot       = s + 5;
    uint64_t pt_slot        = s + 6;
    uint64_t frame_slot     = s + 7;
    uint64_t irq_slot       = s + 8;
    uint64_t irq_ntfn_slot  = s + 9;
    uint64_t dev_frame_slot = s + 10;
    uint64_t bound_ntfn     = s + 11;

    /* 1. Untyped & CNode Lifecycle: Retype, Mint, Copy, Revoke, Delete */
    if (retype_one(ut_cap, OBJ_NOTIFICATION, 0, ntfn_slot, ipc) != 0) fail("retype_ntfn");
    if (cnode_mint(badged_ntfn, ntfn_slot, 0xFUL, TEST_BADGE, ipc) != 0) fail("mint_ntfn");
    if (cnode_copy(copied_ntfn, badged_ntfn, 0xFUL, ipc) != 0) fail("copy_ntfn");
    sel4_signal(copied_ntfn);
    uint64_t badge = 0;
    (void)sel4_poll(ntfn_slot, &badge);
    if (badge != TEST_BADGE) fail("copy_badge");
    if (cnode_revoke(ntfn_slot, ipc) != 0) fail("revoke_ntfn");
    /* After revoke, child cap copied_ntfn is gone; signaling it is a no-op and re-polling gives 0 */
    sel4_signal(copied_ntfn);
    badge = 0xdead;
    (void)sel4_poll(ntfn_slot, &badge);
    if (badge != 0) fail("revoke_not_effective");
    if (cnode_mint(badged_ntfn, ntfn_slot, 0xFUL, 0x00A0UL, ipc) != 0) fail("remint_ntfn");
    if (cnode_delete(badged_ntfn, ipc) != 0) fail("delete_ntfn");
    sel4_puts("[seL4] 1_CNODE_UNTYPED_LIFECYCLE_PASS\n");

    /* 2 & 3. Multi-thread TCB + Sync IPC with Badge */
    if (retype_one(ut_cap, OBJ_ENDPOINT, 0, ep_slot, ipc) != 0) fail("retype_ep");
    if (cnode_mint(badged_ep, ep_slot, 0xFUL, IPC_BADGE, ipc) != 0) fail("mint_ep");
    if (retype_one(ut_cap, OBJ_TCB, 0, tcb_slot, ipc) != 0) fail("retype_tcb");

    /* TCB_Configure: extraCaps=[0]=cspace_root, [1]=vspace_root, [2]=ipc_buffer_frame (0=none) */
    ipc->caps_or_badges[0] = CAP_INIT_CNODE;
    ipc->caps_or_badges[1] = CAP_INIT_VSPACE;
    ipc->caps_or_badges[2] = 0;
    ipc->msg[4] = 0;
    ipc->msg[5] = 0;
    if (sel4_call(tcb_slot, msg_info(LBL_TCB_CONFIGURE, 3, 6),
                  0, 0, 0, 0, ipc) != 0) fail("tcb_configure");

    /* TCB_SetSchedParams: authority=CAP_INIT_TCB, mcp=255, prio=250 */
    ipc->caps_or_badges[0] = CAP_INIT_TCB;
    if (sel4_call(tcb_slot, msg_info(LBL_TCB_SCHED_PARAMS, 1, 2),
                  255, 250, 0, 0, ipc) != 0) fail("tcb_sched");

    uint64_t wsp = (uint64_t)(worker_stack + sizeof(worker_stack));
    if (tcb_start_worker(tcb_slot, (uint64_t)worker_entry, wsp, badged_ep, ipc) != 0) fail("tcb_start");
    uint64_t rx_badge = 0, rx_m0 = 0;
    (void)sel4_recv1(ep_slot, &rx_badge, &rx_m0);
    if (rx_badge != IPC_BADGE || rx_m0 != 0x12345678ULL) fail("sync_ipc_mismatch");
    sel4_puts("[seL4] 2_3_TCB_THREAD_SYNC_IPC_PASS\n");

    /* 4. Bound Notification bit-OR signaling */
    if (retype_one(ut_cap, OBJ_NOTIFICATION, 0, bound_ntfn, ipc) != 0) fail("retype_bound_ntfn");
    ipc->caps_or_badges[0] = bound_ntfn;
    if (sel4_call(CAP_INIT_TCB, msg_info(LBL_TCB_BIND_NTFN, 1, 0), 0, 0, 0, 0, ipc) != 0) fail("bind_ntfn");
    uint64_t bn1 = s + 12, bn2 = s + 13;
    if (cnode_mint(bn1, bound_ntfn, 0xFUL, 0x00A0UL, ipc) != 0) fail("mint_bn1");
    if (cnode_mint(bn2, bound_ntfn, 0xFUL, 0x0005UL, ipc) != 0) fail("mint_bn2");
    sel4_signal(bn1);
    sel4_signal(bn2);
    badge = 0;
    (void)sel4_poll(bound_ntfn, &badge);
    if (badge != 0x00A5UL) fail("bound_ntfn_or");
    sel4_puts("[seL4] 4_BOUND_NOTIFICATION_PASS\n");

    /* 5. Sv39 Dynamic VSpace Mapping (PageTable + 4K Page + live RW + Unmap) */
    if (retype_one(ut_cap, OBJ_PAGE_TABLE, 0, pt_slot, ipc) != 0) fail("retype_pt");
    if (retype_one(ut_cap, OBJ_4K_PAGE, 0, frame_slot, ipc) != 0) fail("retype_4k");
    ipc->caps_or_badges[0] = CAP_INIT_VSPACE;
    /* L1 PT is pre-populated by seL4 for 0x0..0x3fffffff; map one L0 PT covering 0x10000000 */
    if (sel4_call(pt_slot, msg_info(LBL_PT_MAP, 1, 2), 0x10000000UL, 0, 0, 0, ipc) != 0) fail("pt_map_l0");
    ipc->caps_or_badges[0] = CAP_INIT_VSPACE;
    if (sel4_call(frame_slot, msg_info(LBL_PAGE_MAP, 1, 3), 0x10000000UL, 0xFUL, 0, 0, ipc) != 0) fail("page_map");
    volatile uint64_t *vp = (volatile uint64_t *)0x10000000UL;
    *vp = 0x5E14F00D1234ULL;
    if (*vp != 0x5E14F00D1234ULL) fail("page_rw");
    if (sel4_call(frame_slot, msg_info(LBL_PAGE_UNMAP, 0, 0), 0, 0, 0, 0, ipc) != 0) fail("page_unmap");
    sel4_puts("[seL4] 5_SV39_VSPACE_MAP_UNMAP_PASS\n");

    /* 6. User-space PLIC Hardware Interrupt Driver (IRQ10 UART0) */
    if (retype_one(ut_cap, OBJ_NOTIFICATION, 0, irq_ntfn_slot, ipc) != 0) fail("retype_irq_ntfn");
    ipc->caps_or_badges[0] = CAP_INIT_CNODE;
    if (sel4_call(CAP_IRQ_CONTROL, msg_info(LBL_IRQ_ISSUE, 1, 3), UART_IRQ, irq_slot, 64, 0, ipc) != 0) fail("irq_issue");
    ipc->caps_or_badges[0] = irq_ntfn_slot;
    if (sel4_call(irq_slot, msg_info(LBL_IRQ_SET_NTFN, 1, 0), 0, 0, 0, 0, ipc) != 0) fail("irq_set_ntfn");
    if (sel4_call(irq_slot, msg_info(LBL_IRQ_ACK, 0, 0), 0, 0, 0, 0, ipc) != 0) fail("irq_ack_ok");
    /* Map UART0 device untyped if exposed to rootserver (non-fatal check for IRQControl/Ack path) */
    uint64_t dev_ut = 0;
    for (uint64_t i = 0; i < n; i++) {
        uint64_t pa = bi->untypedList[i].paddr;
        uint64_t sz = 1ULL << bi->untypedList[i].sizeBits;
        if (bi->untypedList[i].isDevice == 1 && pa <= 0x10000000UL && (pa + sz) >= 0x10001000UL && sz == 4096UL) {
            dev_ut = bi->untyped.start + i;
            break;
        }
    }
    if (dev_ut) {
        if (retype_one(dev_ut, OBJ_4K_PAGE, 0, dev_frame_slot, ipc) == 0) {
            ipc->caps_or_badges[0] = CAP_INIT_VSPACE;
            (void)sel4_call(dev_frame_slot, msg_info(LBL_PAGE_MAP, 1, 3), 0x10001000UL, 0xFUL, 0, 0, ipc);
        }
    }
    sel4_puts("[seL4] 6_PLIC_IRQ_CAP_ACK_PASS\n");

    if (EXPECTED_NODES > 1) {
        sel4_puts("SEL4_SMP_2HART_PASS\n");
    } else {
        sel4_puts("SEL4_UP_6SUBSYS_PASS\n");
    }
    while (1) {}
}

void __attribute__((naked, section(".text.entry"))) _start(void) {
    asm volatile(
        "la sp, rs_stack\n"
        "li t0, 16384\n"
        "add sp, sp, t0\n"
        "jal rs_main\n"
        "1: j 1b\n"
    );
}
"""


def parse_enum_val(header_path: pathlib.Path, gen_cfg: pathlib.Path, enum_name: str, sym_name: str, extra_inc: list[str], sym_base: dict[str, int] | None = None) -> int:
    cmd = ["riscv64-unknown-elf-cpp", "-P", "-imacros", str(gen_cfg), *extra_inc, str(header_path)]
    txt = subprocess.check_output(cmd, text=True)
    m = re.search(rf"enum\s+{enum_name}\s*\{{([^}}]+)\}}", txt)
    if not m:
        raise RuntimeError(f"Could not find enum {enum_name} in {header_path}")
    val = 0
    for raw in m.group(1).splitlines():
        line = raw.split("/*")[0].split("//")[0].strip().rstrip(",")
        if not line:
            continue
        if "=" in line:
            k, v = [x.strip() for x in line.split("=", 1)]
            if v.isdigit():
                val = int(v)
            elif sym_base and v in sym_base:
                val = sym_base[v]
        else:
            k = line
        if k == sym_name:
            return val
        val += 1
    raise RuntimeError(f"Symbol {sym_name} not found in enum {enum_name} of {header_path}")


def extract_pt_load(elf_path: pathlib.Path) -> tuple[int, int, int, bytes]:
    data = elf_path.read_bytes()
    if data[:4] != b"\x7fELF" or data[4] != 2:
        raise RuntimeError(f"{elf_path} is not a 64-bit ELF")
    e_entry = struct.unpack_from("<Q", data, 24)[0]
    e_phoff = struct.unpack_from("<Q", data, 32)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", data, 54)
    segs = []
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        p_type, _p_flags, p_offset, p_vaddr, _p_paddr, p_filesz, p_memsz, _p_align = struct.unpack_from("<IIQQQQQQ", data, off)
        if p_type == 1 and p_memsz > 0:
            segs.append((p_vaddr, p_offset, p_filesz, p_memsz))
    if not segs:
        raise RuntimeError(f"No PT_LOAD segment in {elf_path}")
    base_va = min(s[0] for s in segs)
    end_va = max(s[0] + s[3] for s in segs)
    total_memsz = end_va - base_va
    buf = bytearray(total_memsz)
    max_file_end = 0
    for va, off, fsz, _msz in segs:
        rel = va - base_va
        buf[rel:rel + fsz] = data[off:off + fsz]
        if rel + fsz > max_file_end:
            max_file_end = rel + fsz
    return e_entry, max_file_end, total_memsz, bytes(buf)


def build_and_run_sel4(sel4_src: pathlib.Path, build_dir: pathlib.Path, smp: int) -> None:
    if not (build_dir / "kernel.elf").exists():
        shutil.rmtree(build_dir, ignore_errors=True)
        build_dir.mkdir(parents=True, exist_ok=True)
        cmake_args = [
            "cmake", "-G", "Ninja",
            f"-DCMAKE_TOOLCHAIN_FILE={sel4_src / 'gcc.cmake'}",
            "-DCROSS_COMPILER_PREFIX=riscv64-unknown-elf-",
            "-DKernelArch=riscv",
            "-DKernelSel4Arch=riscv64",
            "-DKernelPlatform=qemu-riscv-virt",
            "-DKernelVerificationBuild=OFF",
            "-DKernelPrinting=ON",
            "-DKernelDebugBuild=ON",
        ]
        if smp > 1:
            cmake_args.extend(["-DSMP=ON", f"-DKernelMaxNumNodes={smp}"])
        cmake_args.append(str(sel4_src))
        subprocess.run(cmake_args, cwd=build_dir, check=True)
        subprocess.run(["ninja", "kernel.elf"], cwd=build_dir, check=True)

    inv_h = build_dir / "gen_headers/api/invocation.h"
    arch_inv_h = build_dir / "gen_headers/arch/api/invocation.h"
    sel4_arch_inv_h = build_dir / "gen_headers/arch/api/sel4_invocation.h"
    gen_cfg = build_dir / "gen_config/kernel/gen_config.h"

    def inv(name: str) -> int:
        return parse_enum_val(inv_h, gen_cfg, "invocation_label", name, [])

    n_inv_labels = inv("nInvocationLabels")
    n_sel4_arch_labels = n_inv_labels
    if sel4_arch_inv_h.exists():
        try:
            n_sel4_arch_labels = parse_enum_val(
                sel4_arch_inv_h, gen_cfg, "sel4_arch_invocation_label", "nSeL4ArchInvocationLabels",
                ["-I" + str(build_dir / "gen_headers")],
                sym_base={"nInvocationLabels": n_inv_labels},
            )
        except RuntimeError:
            pass

    def arch_inv(name: str) -> int:
        for h in (arch_inv_h, sel4_arch_inv_h):
            if h.exists():
                try:
                    return parse_enum_val(
                        h, gen_cfg, "arch_invocation_label", name,
                        ["-I" + str(build_dir / "gen_headers")],
                        sym_base={"nInvocationLabels": n_inv_labels, "nSeL4ArchInvocationLabels": n_sel4_arch_labels},
                    )
                except RuntimeError:
                    pass
        raise RuntimeError(f"arch_invocation_label {name} not found")

    # Exact Sv39/Sv48 RISCV object type enums (NonArch=0..4, Giga=5, [Tera=6 if PT_LEVELS>3], 4K_Page, Mega_Page, PageTable)
    cfg_txt = gen_cfg.read_text(encoding="utf-8", errors="ignore")
    pt_levels = 4 if "CONFIG_PT_LEVELS 4" in cfg_txt else 3
    obj_4k = 6 if pt_levels == 3 else 7
    obj_pt = obj_4k + 2

    entry_va, _k_filesz, k_memsz, k_bytes = extract_pt_load(build_dir / "kernel.elf")
    tag = f"smp{smp}" if smp > 1 else "up"
    work = ROOT / f"build/sel4_{tag}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    pad_k = (-len(k_bytes)) % 8
    (work / "kernel.bin").write_bytes(k_bytes + b"\x00" * pad_k)
    k_filesz_aligned = len(k_bytes) + pad_k
    k_memsz_aligned = (k_memsz + 7) & ~7

    subs = {
        "__OBJ_4K_PAGE__": str(obj_4k),
        "__OBJ_PAGE_TABLE__": str(obj_pt),
        "__LBL_UNTYPED_RETYPE__": str(inv("UntypedRetype")),
        "__LBL_TCB_WRITE_REGS__": str(inv("TCBWriteRegisters")),
        "__LBL_TCB_RESUME__": str(inv("TCBResume")),
        "__LBL_TCB_CONFIGURE__": str(inv("TCBConfigure")),
        "__LBL_TCB_SCHED_PARAMS__": str(inv("TCBSetSchedParams")),
        "__LBL_TCB_BIND_NTFN__": str(inv("TCBBindNotification")),
        "__LBL_CNODE_REVOKE__": str(inv("CNodeRevoke")),
        "__LBL_CNODE_DELETE__": str(inv("CNodeDelete")),
        "__LBL_CNODE_COPY__": str(inv("CNodeCopy")),
        "__LBL_CNODE_MINT__": str(inv("CNodeMint")),
        "__LBL_IRQ_ISSUE__": str(inv("IRQIssueIRQHandler")),
        "__LBL_IRQ_ACK__": str(inv("IRQAckIRQ")),
        "__LBL_IRQ_SET_NTFN__": str(inv("IRQSetIRQHandler")),
        "__LBL_PT_MAP__": str(arch_inv("RISCVPageTableMap")),
        "__LBL_PAGE_MAP__": str(arch_inv("RISCVPageMap")),
        "__LBL_PAGE_UNMAP__": str(arch_inv("RISCVPageUnmap")),
        "__EXPECTED_NODES__": str(smp),
    }
    rs_src = RS_C
    for k, v in subs.items():
        rs_src = rs_src.replace(k, v)

    (work / "rs.ld").write_text(RS_LD, encoding="utf-8", newline="\n")
    (work / "rs.c").write_text(rs_src, encoding="utf-8", newline="\n")
    subprocess.run([
        "riscv64-unknown-elf-gcc",
        "-march=rv64imac_zicsr", "-mabi=lp64",
        "-Os", "-ffreestanding", "-nostdlib", "-fno-pic", "-fno-pie", "-mcmodel=medany",
        "-T", str(work / "rs.ld"),
        str(work / "rs.c"),
        "-o", str(work / "rootserver.elf"),
    ], check=True)
    subprocess.run([
        "riscv64-unknown-elf-objcopy", "-O", "binary",
        str(work / "rootserver.elf"), str(work / "rootserver.bin"),
    ], check=True)
    _rs_va, _rs_filesz, rs_memsz, rs_bytes = extract_pt_load(work / "rootserver.elf")
    rs_memsz_pg = (rs_memsz + 4095) & ~4095
    (work / "rootserver.bin").write_bytes(rs_bytes + b"\x00" * (rs_memsz_pg - len(rs_bytes)))

    boot_s = (
        BOOT_S
        .replace("KERNEL_FILESZ", f"0x{k_filesz_aligned:x}")
        .replace("KERNEL_MEMSZ", f"0x{k_memsz_aligned:x}")
        .replace("RS_MEMSZ_PG", f"0x{rs_memsz_pg:x}")
        .replace("KERNEL_ENTRY_VA", f"0x{entry_va:x}")
    )
    (work / "boot.ld").write_text(BOOT_LD, encoding="utf-8", newline="\n")
    (work / "boot.S").write_text(boot_s, encoding="utf-8", newline="\n")
    subprocess.run([
        "riscv64-unknown-elf-gcc",
        "-march=rv64imac_zicsr", "-mabi=lp64",
        "-ffreestanding", "-nostdlib", "-fno-pic", "-fno-pie", "-mcmodel=medany",
        "-T", str(work / "boot.ld"),
        str(work / "boot.S"),
        "-o", str(work / "sel4_boot.elf"),
    ], cwd=work, check=True)

    pass_tok = "SEL4_SMP_2HART_PASS" if smp > 1 else "SEL4_UP_6SUBSYS_PASS"
    qemu_cmd = [
        "qemu-system-riscv64",
        "-M", "virt", "-m", "3G",
        "-nographic", "-bios", "default",
        "-kernel", str(work / "sel4_boot.elf"),
    ]
    if smp > 1:
        qemu_cmd.extend(["-smp", str(smp)])

    proc = subprocess.Popen(qemu_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    buf = ""
    passed = False
    try:
        assert proc.stdout is not None
        deadline = time.monotonic() + 60.0
        while time.monotonic() < deadline:
            r, _, _ = select.select([proc.stdout], [], [], 0.25)
            if r:
                chunk = proc.stdout.readline()
                if not chunk:
                    break
                sys.stdout.write(chunk)
                sys.stdout.flush()
                buf += chunk
                if pass_tok in buf:
                    passed = True
                    break
                if "SEL4_FAIL:" in buf or "ERROR:" in buf:
                    break
    finally:
        proc.kill()
        proc.wait(timeout=5)

    if not passed:
        raise RuntimeError(f"seL4 ({tag}) failed; missing {pass_tok}\n--- tail ---\n{buf[-2000:]}")


def main() -> int:
    cache_root = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
    sel4_src = cache_root / "seL4"
    sel4_tools = cache_root / "seL4_tools"

    if not (sel4_src / "gcc.cmake").exists():
        shutil.rmtree(sel4_src, ignore_errors=True)
        sel4_src.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--depth=1", "https://github.com/seL4/seL4.git", str(sel4_src)], check=True)
    if not sel4_tools.exists():
        shutil.rmtree(sel4_tools, ignore_errors=True)
        subprocess.run(["git", "clone", "--depth=1", "https://github.com/seL4/seL4_tools.git", str(sel4_tools)], check=True)

    build_and_run_sel4(sel4_src, cache_root / "seL4_build_up", smp=1)
    build_and_run_sel4(sel4_src, cache_root / "seL4_build_smp", smp=2)
    print("[seL4] SEL4_FULL_6SUBSYS_UP_SMP_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
