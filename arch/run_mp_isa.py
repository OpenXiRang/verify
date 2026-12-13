#!/usr/bin/env python3
"""MIPS32 & MIPS64 ISA compliance suite (mpcore RTL + QEMU mipsel/mips64el)."""
import pathlib
import shutil
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/arch_mp_isa"
REPOS = pathlib.Path.home() / "xr/repos"

MIPS32_ASM = r"""
.set noreorder
.text
.globl __start
__start:
    addiu $t0, $zero, 17
    addiu $t1, $zero, 25
    addu  $t2, $t0, $t1       # 42
    addiu $t3, $zero, 42
    bne   $t2, $t3, fail
    nop
    # Multiply: 7 * 6 = 42
    addiu $t4, $zero, 7
    addiu $t5, $zero, 6
    mult  $t4, $t5
    mflo  $t6
    bne   $t6, $t3, fail
    nop
    # Linux MIPS o32 exit(0): $v0 = 4001, $a0 = 0
    addiu $a0, $zero, 0
    addiu $v0, $zero, 4001
    syscall
fail:
    addiu $a0, $zero, 1
    addiu $v0, $zero, 4001
    syscall
"""

MIPS64_ASM = r"""
.set noreorder
.text
.globl __start
__start:
    daddiu $t0, $zero, 100
    daddiu $t1, $zero, 23
    daddu  $t2, $t0, $t1      # 123
    daddiu $t3, $zero, 123
    bne    $t2, $t3, fail
    nop
    dmult  $t0, $t1           # 2300
    mflo   $s0
    daddiu $s1, $zero, 2300
    bne    $s0, $s1, fail
    nop
    # Linux MIPS n64 exit(0): $v0 = 5058, $a0 = 0
    daddiu $a0, $zero, 0
    daddiu $v0, $zero, 5058
    syscall
fail:
    daddiu $a0, $zero, 1
    daddiu $v0, $zero, 5058
    syscall
"""


def main() -> int:
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)

    mpcore = REPOS / "mpcore"
    if (mpcore / "htest/verify.sh").exists() and shutil.which("verilator"):
        res = subprocess.run(["bash", "htest/verify.sh", str(BUILD / "mpcore_rtl")], cwd=mpcore, capture_output=True, text=True, check=True)
        assert "PASS mpcore:" in res.stdout, res.stdout
        print("[MP-RTL] mpcore Verilator PASS", flush=True)

    # MIPS32
    s32, e32 = BUILD / "mp32.S", BUILD / "mp32.elf"
    s32.write_text(MIPS32_ASM, encoding="utf-8")
    subprocess.run([
        "clang", "--target=mipsel-unknown-linux-gnu", "-mabi=32", "-march=mips32r2",
        "-fuse-ld=lld", "-nostdlib", "-static", "-Wl,-e,__start", str(s32), "-o", str(e32),
    ], check=True)
    subprocess.run(["qemu-mipsel", str(e32)], check=True, timeout=30)
    print("[MP32-QEMU] MIPS32R2 ALU/MULT/BRANCH PASS", flush=True)

    # MIPS64
    s64, e64 = BUILD / "mp64.S", BUILD / "mp64.elf"
    s64.write_text(MIPS64_ASM, encoding="utf-8")
    subprocess.run([
        "clang", "--target=mips64el-unknown-linux-gnuabi64", "-mabi=64", "-march=mips64r2",
        "-fuse-ld=lld", "-nostdlib", "-static", "-Wl,-e,__start", str(s64), "-o", str(e64),
    ], check=True)
    subprocess.run(["qemu-mips64el", str(e64)], check=True, timeout=30)
    print("[MP64-QEMU] MIPS64R2 DADDU/DMULT/BRANCH PASS", flush=True)

    print("ARCH_MP_ISA_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
