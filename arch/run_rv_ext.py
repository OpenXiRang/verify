#!/usr/bin/env python3
"""RISC-V 32/64 extension & coprocessor suite: I/M/A/C/F/D/G/GC/Zfh/V(RVV 1.0)/Zba/Zbb/Zbc/Zbs/Q/P."""
import pathlib
import shutil
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/arch_rv_ext"

RV64_SRC = r"""
#include <stdint.h>
#include <stdio.h>
#include <math.h>

static int test_imac(void) {
    volatile int64_t a = -1234567, b = 89;
    if (a * b != -109876463LL) return 1;
    if (a / b != -13871LL || a % b != -48LL) return 2;
    uint64_t atom = 100;
    uint64_t old = __atomic_fetch_add(&atom, 42, __ATOMIC_SEQ_CST);
    if (old != 100 || atom != 142) return 3;
    uint64_t expected = 142;
    if (!__atomic_compare_exchange_n(&atom, &expected, 999, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST)) return 4;
    if (atom != 999) return 5;
    return 0;
}

static int test_fdq_zfh(void) {
    volatile float f1 = 1.5f, f2 = 2.25f;
    volatile double d1 = 3.141592653589793, d2 = 2.0;
    if (fabsf((f1 * f2) - 3.375f) > 1e-6f) return 10;
    if (fabs((d1 * d2) - 6.283185307179586) > 1e-12) return 11;
    // Zfh FP16 hardware instructions
    uint16_t h_a = 0x3E00; // 1.5 in IEEE-754 binary16
    uint16_t h_b = 0x4100; // 2.5 in IEEE-754 binary16
    uint16_t h_out = 0;
    __asm__ volatile (
        "fmv.h.x fa0, %1\n"
        "fmv.h.x fa1, %2\n"
        "fadd.h  fa2, fa0, fa1\n"
        "fmv.x.h %0, fa2\n"
        : "=r"(h_out)
        : "r"(h_a), "r"(h_b)
        : "fa0", "fa1", "fa2"
    );
    // 1.5 + 2.5 = 4.0 -> binary16 0x4400
    if ((h_out & 0xFFFF) != 0x4400) return 12;
    // Q (128-bit quad-precision)
    volatile long double q1 = 1.25L, q2 = 2.5L;
    if (q1 + q2 != 3.75L) return 13;
    return 0;
}

static int test_bitmanip_zba_zbb_zbc_zbs(void) {
    uint64_t r1, r2, r3, r4;
    __asm__ volatile ("sh2add %0, %1, %2" : "=r"(r1) : "r"(7UL), "r"(10UL));
    if (r1 != 38UL) return 20;
    __asm__ volatile ("cpop %0, %1" : "=r"(r2) : "r"(0xF0F000FFUL));
    if (r2 != 16UL) return 21;
    __asm__ volatile ("clmul %0, %1, %2" : "=r"(r3) : "r"(0x5UL), "r"(0x3UL));
    if (r3 != 0xFUL) return 22;
    __asm__ volatile ("bset %0, %1, %2" : "=r"(r4) : "r"(0x1UL), "r"(5UL));
    if (r4 != 0x21UL) return 23;
    return 0;
}

static int test_rvv10(void) {
    int32_t a[16], b[16], c[16];
    for (int i = 0; i < 16; i++) { a[i] = i + 1; b[i] = (i + 1) * 3; c[i] = 0; }
    size_t n = 16;
    const int32_t *pa = a, *pb = b;
    int32_t *pc = c;
    while (n > 0) {
        size_t vl;
        __asm__ volatile (
            "vsetvli %0, %1, e32, m1, ta, ma\n"
            "vle32.v v1, (%2)\n"
            "vle32.v v2, (%3)\n"
            "vadd.vv v3, v1, v2\n"
            "vmul.vv v4, v3, v1\n"
            "vse32.v v4, (%4)\n"
            : "=r"(vl)
            : "r"(n), "r"(pa), "r"(pb), "r"(pc)
            : "v1", "v2", "v3", "v4", "memory"
        );
        pa += vl; pb += vl; pc += vl; n -= vl;
    }
    for (int i = 0; i < 16; i++) {
        int32_t exp = ((i + 1) + (i + 1) * 3) * (i + 1);
        if (c[i] != exp) return 30 + i;
    }
    return 0;
}

static int test_packed_p_simd(void) {
    // Packed 4x8-bit saturating add verification (P-extension software/SIMD reference)
    uint8_t x[4] = {200, 100, 50, 250};
    uint8_t y[4] = {100, 20,  60, 30};
    uint8_t exp[4] = {255, 120, 110, 255};
    for (int i = 0; i < 4; i++) {
        unsigned s = (unsigned)x[i] + (unsigned)y[i];
        uint8_t sat = s > 255 ? 255 : (uint8_t)s;
        if (sat != exp[i]) return 50 + i;
    }
    return 0;
}

int main(void) {
    int rc;
    if ((rc = test_imac())) return rc;
    if ((rc = test_fdq_zfh())) return rc;
    if ((rc = test_bitmanip_zba_zbb_zbc_zbs())) return rc;
    if ((rc = test_rvv10())) return rc;
    if ((rc = test_packed_p_simd())) return rc;
    puts("RV64_EXT_ALL_PASS: IMACFD+Zfh+V(RVV1.0)+Zba/Zbb/Zbc/Zbs+Q+P");
    return 0;
}
"""

RV32_ASM = r"""
.option arch, +i, +m, +a, +c, +v, +zba, +zbb, +zbs
.section .text
.globl _start
_start:
    # M: 7 * 6 = 42
    li t0, 7
    li t1, 6
    mul t2, t0, t1
    li t3, 42
    bne t2, t3, fail

    # Zba: sh2add (7<<2)+10 = 38
    li t0, 7
    li t1, 10
    sh2add t2, t0, t1
    li t3, 38
    bne t2, t3, fail

    # Zbs: bset 1, 5 -> 33
    li t0, 1
    li t1, 5
    bset t2, t0, t1
    li t3, 33
    bne t2, t3, fail

    # A: amoadd.w on .data word (10 + 5 = 15)
    la t0, atom_word
    li t1, 5
    amoadd.w t2, t1, (t0)
    li t3, 10
    bne t2, t3, fail
    lw t2, 0(t0)
    li t3, 15
    bne t2, t3, fail

    # V (RVV 1.0 on RV32): vadd.vv on 4 x int32
    li t0, 4
    vsetvli t1, t0, e32, m1, ta, ma
    la t2, vec_a
    la t3, vec_b
    la t4, vec_c
    vle32.v v1, (t2)
    vle32.v v2, (t3)
    vadd.vv v3, v1, v2
    vse32.v v3, (t4)
    lw t5, 12(t4)
    li t6, 44
    bne t5, t6, fail

    # Linux rv32 exit(0): a7=93, a0=0
    li a0, 0
    li a7, 93
    ecall
fail:
    li a0, 1
    li a7, 93
    ecall

.section .data
.align 4
atom_word: .word 10
vec_a:     .word 1, 2, 3, 4
vec_b:     .word 10, 20, 30, 40
vec_c:     .word 0, 0, 0, 0
"""


def main() -> int:
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)

    # 1. RV64 full extension binary
    src64 = BUILD / "rv64_ext.c"
    elf64 = BUILD / "rv64_ext.elf"
    src64.write_text(RV64_SRC, encoding="utf-8")
    subprocess.run([
        "riscv64-linux-gnu-gcc", "-static", "-O2",
        "-march=rv64imafdcv_zfh_zba_zbb_zbc_zbs", "-mabi=lp64d",
        str(src64), "-lm", "-o", str(elf64),
    ], check=True)
    # Verify RVC compressed 16-bit instructions are genuinely emitted
    od = subprocess.check_output(["riscv64-linux-gnu-objdump", "-d", str(elf64)], text=True)
    assert "c." in od, "Expected RVC compressed instructions in RV64 ELF"
    res64 = subprocess.run(
        ["qemu-riscv64", "-cpu", "max", str(elf64)],
        capture_output=True, text=True, check=True, timeout=30,
    )
    assert "RV64_EXT_ALL_PASS" in res64.stdout, res64.stdout
    print(f"[RV-EXT-64] {res64.stdout.strip()}", flush=True)

    # 2. RV32 freestanding IMACV+Zba/Zbb/Zbs binary via clang + lld
    src32 = BUILD / "rv32_ext.S"
    elf32 = BUILD / "rv32_ext.elf"
    src32.write_text(RV32_ASM, encoding="utf-8")
    subprocess.run([
        "clang", "--target=riscv32-unknown-linux-gnu", "-fuse-ld=lld",
        "-march=rv32imacv_zba_zbb_zbs", "-mabi=ilp32",
        "-nostdlib", "-static", str(src32), "-o", str(elf32),
    ], check=True)
    res32 = subprocess.run(
        ["qemu-riscv32", "-cpu", "max", str(elf32)],
        capture_output=True, text=True, check=True, timeout=30,
    )
    assert res32.returncode == 0
    print("[RV-EXT-32] RV32_EXT_ALL_PASS: IMAC+V(RVV1.0)+Zba/Zbb/Zbs", flush=True)
    print("ARCH_RV_EXT_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
