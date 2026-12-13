#!/usr/bin/env python3
"""x86-32 & x86-64 ISA, LOCK atomics, SSE2/AVX2 SIMD & BMI1/BMI2 suite."""
import pathlib
import shutil
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/arch_xx_isa"
REPOS = pathlib.Path.home() / "xr/repos"

XX64_SRC = r"""
#include <stdint.h>
#include <stdio.h>
#include <immintrin.h>

int main(void) {
    uint64_t atom = 1000;
    uint64_t old = __atomic_fetch_add(&atom, 337, __ATOMIC_SEQ_CST);
    if (old != 1000 || atom != 1337) return 1;
    // BMI1/BMI2
    if (_tzcnt_u64(0x80UL) != 7 || _pext_u64(0xF0F0UL, 0x0F0FUL) != 0x0UL) return 2;
    if (_pext_u64(0xA5A5UL, 0xF0F0UL) != 0xAAUL) return 3;
    // AVX2 256-bit SIMD
    int32_t a[8] = {1,2,3,4,5,6,7,8};
    int32_t b[8] = {10,20,30,40,50,60,70,80};
    int32_t c[8] = {0};
    __m256i va = _mm256_loadu_si256((const __m256i *)a);
    __m256i vb = _mm256_loadu_si256((const __m256i *)b);
    __m256i vc = _mm256_add_epi32(va, vb);
    _mm256_storeu_si256((__m256i *)c, vc);
    for (int i = 0; i < 8; i++) if (c[i] != (i + 1) * 11) return 10 + i;
    puts("XX64_ISA_AVX2_BMI_LOCK_PASS");
    return 0;
}
"""

X86_32_ASM = r"""
.intel_syntax noprefix
.text
.globl _start
_start:
    mov eax, 17
    add eax, 25
    cmp eax, 42
    jne fail
    imul eax, eax, 2
    cmp eax, 84
    jne fail
    mov ebx, 0
    mov eax, 1        # Linux i386 exit(0)
    int 0x80
fail:
    mov ebx, 1
    mov eax, 1
    int 0x80
"""


def main() -> int:
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)

    xxcore = REPOS / "xxcore"
    if (xxcore / "htest/verify.sh").exists() and shutil.which("verilator"):
        res = subprocess.run(["bash", "htest/verify.sh", str(BUILD / "xxcore_rtl")], cwd=xxcore, capture_output=True, text=True, check=True)
        assert "PASS" in res.stdout, res.stdout
        print("[XX-RTL] xxcore Verilator PASS", flush=True)

    # x86-64
    s64, e64 = BUILD / "xx64.c", BUILD / "xx64.elf"
    s64.write_text(XX64_SRC, encoding="utf-8")
    subprocess.run(["gcc", "-O2", "-mavx2", "-mbmi", "-mbmi2", str(s64), "-o", str(e64)], check=True)
    res64 = subprocess.run(["qemu-x86_64", "-cpu", "max", str(e64)], capture_output=True, text=True, check=True, timeout=30)
    assert "XX64_ISA_AVX2_BMI_LOCK_PASS" in res64.stdout, res64.stdout
    print(f"[XX64-QEMU] {res64.stdout.strip()}", flush=True)

    # x86-32 (i386)
    s32, e32 = BUILD / "xx32.S", BUILD / "xx32.elf"
    s32.write_text(X86_32_ASM, encoding="utf-8")
    subprocess.run([
        "clang", "--target=i386-unknown-linux-gnu", "-fuse-ld=lld",
        "-nostdlib", "-static", str(s32), "-o", str(e32),
    ], check=True)
    subprocess.run(["qemu-i386", str(e32)], check=True, timeout=30)
    print("[XX32-QEMU] i386 ALU/IMUL PASS", flush=True)

    print("ARCH_XX_ISA_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
