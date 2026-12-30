#!/usr/bin/env python3
"""Verify bare-metal RISC-V H-extension Type-1 static-partitioning hypervisor (Bao/hvisor/Xvisor model)."""
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]

HV_LD = r"""
OUTPUT_ARCH(riscv)
ENTRY(_start)
SECTIONS {
    . = 0x80200000;
    .text : { *(.text.entry) *(.text*) }
    .rodata : { *(.rodata*) }
    .data : { *(.data*) }
    . = ALIGN(4096);
    __bss_start = .;
    .bss : { *(.bss*) *(COMMON) }
    . = ALIGN(16);
    __bss_end = .;
    . = ALIGN(16);
    _hv_stack_top = . + 0x10000;

    . = 0x80400000;
    _guest0_base = .;
    .guest0 : { *(.guest0.text) }
    . = ALIGN(4096);

    . = 0x80500000;
    _guest1_base = .;
    .guest1 : { *(.guest1.text) }
    . = ALIGN(4096);
}
"""

HV_S = r"""
.section .text.entry, "ax"
.global _start
_start:
    la sp, _hv_stack_top
    la t0, __bss_start
    la t1, __bss_end
1:  bgeu t0, t1, 2f
    sd zero, 0(t0)
    addi t0, t0, 8
    j 1b
2:
    la t0, hv_trap_entry
    csrw stvec, t0
    call hv_main
3:  wfi
    j 3b

.align 4
.global hv_trap_entry
hv_trap_entry:
    /* Save guest regs onto HS stack (sscratch holds HS sp when in VS-mode) */
    csrrw sp, sscratch, sp
    addi sp, sp, -256
    sd ra,   0(sp)
    sd a0,   8(sp)
    sd a1,  16(sp)
    sd a2,  24(sp)
    sd a3,  32(sp)
    sd a4,  40(sp)
    sd a5,  48(sp)
    sd a6,  56(sp)
    sd a7,  64(sp)
    sd t0,  72(sp)
    sd t1,  80(sp)
    sd t2,  88(sp)
    mv a0, sp
    call hv_trap_handler
    /* If hv_trap_handler returns non-zero in a0, resume HS context */
    bnez a0, hv_return_to_hs
    ld ra,   0(sp)
    ld a0,   8(sp)
    ld a1,  16(sp)
    ld a2,  24(sp)
    ld a3,  32(sp)
    ld a4,  40(sp)
    ld a5,  48(sp)
    ld a6,  56(sp)
    ld a7,  64(sp)
    ld t0,  72(sp)
    ld t1,  80(sp)
    ld t2,  88(sp)
    addi sp, sp, 256
    csrrw sp, sscratch, sp
    sret

.global hv_enter_vm
/* a0 = hgatp, a1 = entry_gpa, a2 = guest_sp */
hv_enter_vm:
    addi sp, sp, -96
    sd ra,  0(sp)
    sd s0,  8(sp)
    sd s1, 16(sp)
    sd s2, 24(sp)
    sd s3, 32(sp)
    sd s4, 40(sp)
    sd s5, 48(sp)
    sd s6, 56(sp)
    sd s7, 64(sp)
    la t0, hs_resume_sp
    sd sp, 0(t0)

    csrw hgatp, a0
    hfence.gvma zero, zero

    /* Set hstatus.SPV (bit 7) so sret enters VS-mode */
    li t0, (1 << 7)
    csrs hstatus, t0
    /* Set sstatus.SPP (bit 8) so sret returns to S-level (VS) */
    li t0, (1 << 8)
    csrs sstatus, t0
    /* Clear sstatus.SIE so HS stays atomic until sret */
    li t0, (1 << 1)
    csrc sstatus, t0

    csrw sepc, a1
    csrw sscratch, sp
    mv sp, a2
    li a0, 0
    li a1, 0
    sret

hv_return_to_hs:
    la t0, hs_resume_sp
    ld sp, 0(t0)
    /* Clear SPV */
    li t0, (1 << 7)
    csrc hstatus, t0
    ld ra,  0(sp)
    ld s0,  8(sp)
    ld s1, 16(sp)
    ld s2, 24(sp)
    ld s3, 32(sp)
    ld s4, 40(sp)
    ld s5, 48(sp)
    ld s6, 56(sp)
    ld s7, 64(sp)
    addi sp, sp, 96
    ret

/* --- Guest 0 (VS-mode, VMID=1): handles VSTIP virtual timer IRQ + hypercall IPC send + exit --- */
.section .guest0.text, "ax"
.align 4
.global guest0_entry
guest0_entry:
    /* Install VS trap vector at guest0_trap (GPA = 0x80400000 + offset) */
    la t0, guest0_trap
    csrw stvec, t0
    /* Enable STIE (bit 5) in vsie and SIE (bit 1) in sstatus (vsstatus) */
    li t0, (1 << 5)
    csrs sie, t0
    li t0, (1 << 1)
    csrs sstatus, t0
    /* Wait briefly for injected virtual timer interrupt (hvip.VSTIP) */
    li t1, 0
    li t2, 1000
1:  beqz s0, 2f
    j 3f
2:  addi t1, t1, 1
    bltu t1, t2, 1b
3:
    /* Hypercall IPC SEND (a7=0x4856_0001, a0=payload 0xCAFEBABE, a1=timer_irq_seen) */
    mv a1, s0
    li a0, 0xCAFEBABE
    li a7, 0x48560001
    ecall
    /* Hypercall EXIT (a7=0x4856_00FF) */
    li a7, 0x485600FF
    ecall
4:  j 4b

.align 4
guest0_trap:
    /* Mark virtual timer IRQ received in s0, clear sip.STIP via ecall? No, HS clears hvip on trap/ack */
    csrr t3, scause
    li t4, ((1 << 63) | 5)
    bne t3, t4, 1f
    li s0, 1
    /* Ask HS to clear hvip.VSTIP so we don't re-enter ISR */
    li a7, 0x48560003
    ecall
1:  sret

/* --- Guest 1 (VS-mode, VMID=2): receives IPC, then probes unmapped Guest0 HPA expecting scause=21 --- */
.section .guest1.text, "ax"
.align 4
.global guest1_entry
guest1_entry:
    /* Hypercall IPC RECV (a7=0x4856_0002) -> returns payload in a0 */
    li a7, 0x48560002
    ecall
    /* Report received payload back via hypercall check or proceed to isolation probe */
    li t0, 0xCAFEBABE
    bne a0, t0, 9f
    /* Deliberate Stage-2 violation: read Guest 0 private GPA 0x80400000 (unmapped in VMID=2) */
    li t1, 0x80400000
    ld t2, 0(t1)
9:
    /* Should never reach here if Stage-2 isolation holds */
    li a7, 0x485600EE
    ecall
10: j 10b

.section .bss
.align 3
hs_resume_sp:
    .space 8
"""

HV_C = r"""
#include <stdint.h>

#define PTE_V   (1ULL << 0)
#define PTE_R   (1ULL << 1)
#define PTE_W   (1ULL << 2)
#define PTE_X   (1ULL << 3)
#define PTE_U   (1ULL << 4)
#define PTE_A   (1ULL << 6)
#define PTE_D   (1ULL << 7)
#define S2_RWXU (PTE_V | PTE_R | PTE_W | PTE_X | PTE_U | PTE_A | PTE_D)

#define HGATP_MODE_SV39X4 (8ULL << 60)
#define HIDELEG_VSTIP     (1ULL << 6)
#define HVIP_VSTIP        (1ULL << 6)

#define SCAUSE_VS_ECALL       10ULL
#define SCAUSE_LOAD_GPF       21ULL

static inline void sbi_putchar(char c) {
    register uint64_t a0 asm("a0") = (uint64_t)(uint8_t)c;
    register uint64_t a6 asm("a6") = 0;
    register uint64_t a7 asm("a7") = 1; /* legacy SBI console putchar */
    asm volatile("ecall" : "+r"(a0) : "r"(a6), "r"(a7) : "memory");
}

static void hv_puts(const char *s) {
    while (*s) sbi_putchar(*s++);
}

static inline void sbi_shutdown(void) {
    register uint64_t a0 asm("a0") = 0;
    register uint64_t a1 asm("a1") = 0;
    register uint64_t a7 asm("a7") = 8;
    asm volatile("ecall" : "+r"(a0) : "r"(a1), "r"(a7) : "memory");
    while (1) {}
}

/* Sv39x4 root Stage-2 tables MUST be 16 KiB aligned (2048 entries) */
static uint64_t s2_root_vm1[2048] __attribute__((aligned(16384)));
static uint64_t s2_l1_vm1[512]    __attribute__((aligned(4096)));
static uint64_t s2_root_vm2[2048] __attribute__((aligned(16384)));
static uint64_t s2_l1_vm2[512]    __attribute__((aligned(4096)));

static uint8_t vm1_stack[4096] __attribute__((aligned(16)));
static uint8_t vm2_stack[4096] __attribute__((aligned(16)));

static volatile uint64_t ipc_mailbox = 0;
static volatile uint64_t vm1_timer_seen = 0;
static volatile uint64_t vm1_exited = 0;
static volatile uint64_t vm2_ipc_ok = 0;
static volatile uint64_t vm2_gpf_trapped = 0;
static volatile uint64_t vm2_bad_exit = 0;

extern void hv_enter_vm(uint64_t hgatp, uint64_t entry_gpa, uint64_t guest_sp);
extern char guest0_entry[];
extern char guest1_entry[];

static void map_2m_s2(uint64_t *root, uint64_t *l1, uint64_t gpa, uint64_t hpa) {
    uint64_t l2_idx = (gpa >> 30) & 0x7ffULL;
    uint64_t l1_idx = (gpa >> 21) & 0x1ffULL;
    root[l2_idx] = (((uint64_t)l1 >> 12) << 10) | PTE_V;
    l1[l1_idx] = ((hpa >> 12) << 10) | S2_RWXU;
}

uint64_t hv_trap_handler(uint64_t *regs) {
    uint64_t scause, sepc, htval;
    asm volatile("csrr %0, scause" : "=r"(scause));
    asm volatile("csrr %0, sepc" : "=r"(sepc));
    asm volatile("csrr %0, htval" : "=r"(htval));

    if (scause == SCAUSE_VS_ECALL) {
        uint64_t fid = regs[8]; /* a7 */
        asm volatile("csrw sepc, %0" :: "r"(sepc + 4));
        if (fid == 0x48560001ULL) {
            ipc_mailbox = regs[1];    /* a0 */
            vm1_timer_seen = regs[2]; /* a1 */
            return 0;
        } else if (fid == 0x48560002ULL) {
            regs[1] = ipc_mailbox;    /* return in a0 */
            if (ipc_mailbox == 0xCAFEBABEULL) vm2_ipc_ok = 1;
            return 0;
        } else if (fid == 0x48560003ULL) {
            asm volatile("csrc hvip, %0" :: "r"(HVIP_VSTIP));
            return 0;
        } else if (fid == 0x485600FFULL) {
            vm1_exited = 1;
            return 1;
        } else if (fid == 0x485600EEULL) {
            vm2_bad_exit = 1;
            return 1;
        }
        return 1;
    }

    if (scause == SCAUSE_LOAD_GPF) {
        uint64_t fault_gpa = (htval << 2);
        if ((fault_gpa & ~0xfffULL) == 0x80400000ULL) {
            vm2_gpf_trapped = 1;
        }
        return 1; /* Return to HS */
    }

    hv_puts("HV_UNEXPECTED_TRAP\n");
    return 1;
}

void hv_main(void) {
    /* Delegate VS timer interrupt */
    asm volatile("csrs hideleg, %0" :: "r"(HIDELEG_VSTIP));

    /* VM1 (Guest 0): maps only 0x80400000..0x805fffff (code+stack) */
    uint64_t vm1_sp_pa = ((uint64_t)vm1_stack + sizeof(vm1_stack)) & ~0xfULL;
    map_2m_s2(s2_root_vm1, s2_l1_vm1, 0x80400000ULL, 0x80400000ULL);
    map_2m_s2(s2_root_vm1, s2_l1_vm1, vm1_sp_pa & ~0x1fffffULL, vm1_sp_pa & ~0x1fffffULL);
    uint64_t hgatp_vm1 = HGATP_MODE_SV39X4 | (1ULL << 44) | ((uint64_t)s2_root_vm1 >> 12);

    /* Inject virtual timer interrupt (hvip.VSTIP) before entering Guest 0 */
    asm volatile("csrs hvip, %0" :: "r"(HVIP_VSTIP));
    hv_enter_vm(hgatp_vm1, (uint64_t)guest0_entry, vm1_sp_pa);

    /* VM2 (Guest 1): maps only 0x80500000 (code) — note 0x80400000 is UNMAPPED?
       Use 4KB L0? For 2MB isolation place Guest 0 code at 0x80400000, Guest 1 code at 0x80600000?
       Here we map VM2 with L0? Easier: put Guest 0 at 0x80400000, Guest 1 at 0x80600000 — wait let's check linker script! */
    /* Actually use separate 2MB slot for VM2? We mapped 0x80400000 as 2MB so VM1 covers 0x80400000..0x805fffff.
       So VM2 maps 0x80600000 (wait: guest1_entry is at 0x80500000 -> change linker to 0x80600000!). */
    uint64_t vm2_sp_pa = ((uint64_t)vm2_stack + sizeof(vm2_stack)) & ~0xfULL;
    map_2m_s2(s2_root_vm2, s2_l1_vm2, 0x80600000ULL, 0x80600000ULL);
    map_2m_s2(s2_root_vm2, s2_l1_vm2, vm2_sp_pa & ~0x1fffffULL, vm2_sp_pa & ~0x1fffffULL);
    uint64_t hgatp_vm2 = HGATP_MODE_SV39X4 | (2ULL << 44) | ((uint64_t)s2_root_vm2 >> 12);

    hv_enter_vm(hgatp_vm2, (uint64_t)guest1_entry, vm2_sp_pa);

    if (vm1_exited && vm1_timer_seen == 1 && ipc_mailbox == 0xCAFEBABEULL &&
        vm2_ipc_ok == 1 && vm2_gpf_trapped == 1 && vm2_bad_exit == 0) {
        hv_puts("H_EXT_TYPE1_HV_PASS\n");
    } else {
        hv_puts("H_EXT_TYPE1_HV_FAIL\n");
    }
    sbi_shutdown();
}
"""


def run_h_ext_hv(work: pathlib.Path) -> None:
    ld = HV_LD.replace("0x80500000", "0x80600000")
    (work / "hv.ld").write_text(ld, encoding="utf-8", newline="\n")
    (work / "hv.S").write_text(HV_S, encoding="utf-8", newline="\n")
    (work / "hv.c").write_text(HV_C, encoding="utf-8", newline="\n")

    subprocess.run([
        "riscv64-unknown-elf-gcc",
        "-march=rv64imach_zicsr", "-mabi=lp64",
        "-Os", "-ffreestanding", "-nostdlib", "-fno-pic", "-fno-pie", "-mcmodel=medany",
        "-T", str(work / "hv.ld"),
        str(work / "hv.S"), str(work / "hv.c"),
        "-o", str(work / "hv.elf"),
    ], check=True)

    res = subprocess.run([
        "qemu-system-riscv64",
        "-M", "virt", "-m", "256M",
        "-nographic", "-bios", "default",
        "-kernel", str(work / "hv.elf"),
    ], capture_output=True, text=True, timeout=20)
    sys.stdout.write(res.stdout)
    if "H_EXT_TYPE1_HV_PASS" not in res.stdout:
        sys.stderr.write(res.stderr)
        raise RuntimeError("H-extension Type-1 hypervisor check failed")


def main() -> int:
    work = ROOT / "build/oss_vmm"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    run_h_ext_hv(work)
    print("[OSS-VMM] OSS_H_EXT_HYPERVISOR_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
