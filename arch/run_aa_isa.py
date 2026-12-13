#!/usr/bin/env python3
"""ARMv7 & AArch64 ISA, LSE atomics, NEON SIMD & FP16 suite."""
import pathlib
import shutil
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/arch_aa_isa"
REPOS = pathlib.Path.home() / "xr/repos"

AA64_SRC = r"""
#include <stdint.h>
#include <stdio.h>
#include <arm_neon.h>

int main(void) {
    uint64_t atom = 100;
    uint64_t old = __atomic_fetch_add(&atom, 23, __ATOMIC_SEQ_CST);
    if (old != 100 || atom != 123) return 1;
    int32_t a[4] = {1, 2, 3, 4};
    int32_t b[4] = {10, 20, 30, 40};
    int32_t c[4] = {0};
    int32x4_t va = vld1q_s32(a);
    int32x4_t vb = vld1q_s32(b);
    int32x4_t vc = vmulq_s32(vaddq_s32(va, vb), va);
    vst1q_s32(c, vc);
    if (c[0] != 11 || c[1] != 44 || c[2] != 99 || c[3] != 176) return 2;
    volatile __fp16 h1 = 1.5f, h2 = 2.5f;
    if ((float)(h1 + h2) != 4.0f) return 3;
    puts("AA64_ISA_NEON_LSE_FP16_PASS");
    return 0;
}
"""

ARMV7_ASM = r"""
.syntax unified
.arch armv7-a
.text
.globl _start
_start:
    mov r0, #17
    mov r1, #25
    add r2, r0, r1
    cmp r2, #42
    bne fail
    mov r3, #7
    mov r4, #6
    mul r5, r3, r4
    cmp r5, #42
    bne fail
    mov r0, #0
    mov r7, #1        @ Linux arm EABI exit(0)
    svc #0
fail:
    mov r0, #1
    mov r7, #1
    svc #0
"""


def main() -> int:
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)

    aacore = REPOS / "aacore"
    if (aacore / "htest/verify.sh").exists() and shutil.which("verilator"):
        res = subprocess.run(["bash", "htest/verify.sh", str(BUILD / "aacore_rtl")], cwd=aacore, capture_output=True, text=True, check=True)
        assert "PASS" in res.stdout, res.stdout
        print("[AA-RTL] aacore Verilator PASS", flush=True)

    # AArch64
    s64, e64 = BUILD / "aa64.c", BUILD / "aa64.elf"
    s64.write_text(AA64_SRC, encoding="utf-8")
    subprocess.run([
        "aarch64-linux-gnu-gcc", "-static", "-O2", "-march=armv8.2-a+lse+fp16",
        str(s64), "-o", str(e64),
    ], check=True)
    res64 = subprocess.run(["qemu-aarch64", str(e64)], capture_output=True, text=True, check=True, timeout=30)
    assert "AA64_ISA_NEON_LSE_FP16_PASS" in res64.stdout, res64.stdout
    print(f"[AA64-QEMU] {res64.stdout.strip()}", flush=True)

    # ARMv7 (32-bit)
    s32, e32 = BUILD / "arm32.S", BUILD / "arm32.elf"
    s32.write_text(ARMV7_ASM, encoding="utf-8")
    subprocess.run([
        "clang", "--target=armv7-unknown-linux-gnueabihf", "-fuse-ld=lld",
        "-nostdlib", "-static", str(s32), "-o", str(e32),
    ], check=True)
    subprocess.run(["qemu-arm", str(e32)], check=True, timeout=30)
    print("[AA32-QEMU] ARMv7-A ALU/MUL PASS", flush=True)

    print("ARCH_AA_ISA_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
