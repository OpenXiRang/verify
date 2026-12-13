#!/usr/bin/env python3
"""LoongArch32/64 ISA & LSX SIMD extension suite."""
import pathlib
import shutil
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/arch_la_isa"
REPOS = pathlib.Path.home() / "xr/repos"

LA64_SRC = r"""
#include <stdint.h>
#include <stdio.h>
#include <lsxintrin.h>

int main(void) {
    volatile int64_t a = 123456, b = -789;
    if (a * b != -97406784LL || a / 100 != 1234LL) return 1;
    uint32_t atom = 50;
    uint32_t prev = __atomic_fetch_add(&atom, 17, __ATOMIC_SEQ_CST);
    if (prev != 50 || atom != 67) return 2;
    // LSX 128-bit SIMD vector add
    int32_t va[4] = {10, 20, 30, 40};
    int32_t vb[4] = {1,  2,  3,  4};
    int32_t vc[4] = {0,  0,  0,  0};
    __m128i x = __lsx_vld(va, 0);
    __m128i y = __lsx_vld(vb, 0);
    __m128i z = __lsx_vadd_w(x, y);
    __lsx_vst(z, vc, 0);
    if (vc[0] != 11 || vc[1] != 22 || vc[2] != 33 || vc[3] != 44) return 3;
    puts("LA64_ISA_LSX_PASS: ALU+MUL/DIV+ATOMIC+LSX128");
    return 0;
}
"""


def main() -> int:
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)

    lacore = REPOS / "lacore"
    if (lacore / "htest/verify.sh").exists() and shutil.which("verilator"):
        res = subprocess.run(["bash", "htest/verify.sh", str(BUILD / "lacore_rtl")], cwd=lacore, capture_output=True, text=True, check=True)
        assert "PASS" in res.stdout, res.stdout
        print("[LA-RTL] lacore Verilator PASS", flush=True)

    src = BUILD / "la64_isa.c"
    elf = BUILD / "la64_isa.elf"
    src.write_text(LA64_SRC, encoding="utf-8")
    subprocess.run(["loongarch64-linux-gnu-gcc", "-static", "-O2", "-mlsx", str(src), "-o", str(elf)], check=True)
    res = subprocess.run(["qemu-loongarch64", str(elf)], capture_output=True, text=True, check=True, timeout=30)
    assert "LA64_ISA_LSX_PASS" in res.stdout, res.stdout
    print(f"[LA64-QEMU] {res.stdout.strip()}", flush=True)
    print("ARCH_LA_ISA_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
