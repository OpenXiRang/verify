#!/usr/bin/env python3
"""Official riscv-software-src/riscv-tests ISA compliance suite (RV32 & RV64 IMACFD + M/S CSR)."""
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILD = ROOT / "build/arch_rv_isa"


def find_or_clone_riscv_tests() -> pathlib.Path:
    for cand in (
        pathlib.Path.home() / "xr/repos/rvcore/third_party/riscv-tests",
        pathlib.Path.home() / "xr/repos/kianv/third_party/riscv-tests",
        pathlib.Path("/tmp/arch-cache/riscv-tests"),
    ):
        if (cand / "isa/rv64ui/add.S").exists() and (cand / "env/p/riscv_test.h").exists():
            return cand
    dst = pathlib.Path("/tmp/arch-cache/riscv-tests")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        shutil.rmtree(dst)
    print("Cloning official riscv-software-src/riscv-tests...", flush=True)
    subprocess.run(
        ["git", "clone", "--depth=1", "--recursive", "https://github.com/riscv-software-src/riscv-tests.git", str(dst)],
        check=True,
    )
    return dst


def make_virt_env(env_dir: pathlib.Path, xlen: int) -> tuple[pathlib.Path, pathlib.Path]:
    """Minimal QEMU virt env header & linker script using SiFive test finisher (0x100000)."""
    env_dir.mkdir(parents=True, exist_ok=True)
    ld = env_dir / "link.ld"
    ld.write_text("""OUTPUT_ARCH("riscv")
ENTRY(_start)
SECTIONS {
  . = 0x80000000;
  .text.init : { *(.text.init) }
  . = ALIGN(0x1000);
  .tohost : { *(.tohost) }
  . = ALIGN(0x1000);
  .text : { *(.text*) }
  . = ALIGN(0x1000);
  .data : { *(.data*) *(.sdata*) }
  .bss  : { *(.bss*) *(.sbss*) }
  _end = .;
}
""", encoding="utf-8")

    # Patch RVTEST_PASS / RVTEST_FAIL to write SiFive Test Finisher at 0x100000:
    # PASS = 0x5555 (exit 0), FAIL = (code << 16) | 0x3333 (exit non-zero)
    hdr = env_dir / "riscv_test.h"
    hdr.write_text(f"""#ifndef _ENV_VIRT_RISCV_TEST_H
#define _ENV_VIRT_RISCV_TEST_H
#include "encoding.h"

#define RVTEST_RV{xlen}U                                                \
  .macro init;                                                          \
  li t0, (MSTATUS_FS | MSTATUS_VS);                                     \
  csrs mstatus, t0;                                                     \
  .endm

#define RVTEST_RV{xlen}UF RVTEST_RV{xlen}U
#define RVTEST_RV{xlen}M  RVTEST_RV{xlen}U
#define RVTEST_RV{xlen}S  RVTEST_RV{xlen}U

#define RVTEST_CODE_BEGIN                                               \
  .section .text.init;                                                  \
  .align 6;                                                             \
  .globl _start;                                                        \
_start:                                                                 \
  la t0, _trap_fail;                                                    \
  csrw mtvec, t0;                                                       \
  init;                                                                 \
  j _test_entry;                                                        \
  .align 4;                                                             \
_trap_fail:                                                             \
  li t0, 0x100000;                                                      \
  li t1, 0x00FF3333;                                                    \
  sw t1, 0(t0);                                                         \
1: j 1b;                                                                \
_test_entry:

#define RVTEST_PASS                                                     \
  fence;                                                                \
  li t0, 0x100000;                                                      \
  li t1, 0x5555;                                                        \
  sw t1, 0(t0);                                                         \
1: j 1b;

#define TESTNUM gp
#define RVTEST_FAIL                                                     \
  fence;                                                                \
  slli t1, TESTNUM, 16;                                                 \
  li   t2, 0x3333; or t1, t1, t2;                                                  \
  li   t0, 0x100000;                                                    \
  sw   t1, 0(t0);                                                       \
1: j 1b;

#define RVTEST_CODE_END
#define RVTEST_DATA_BEGIN .data; .align 4;
#define RVTEST_DATA_END
#define EXTRA_DATA
#endif
""", encoding="utf-8")
    return ld, env_dir


TESTS = [
    # (name, xlen, march, mabi, rel_src)
    ("rv32ui-p-add",     32, "rv32imac_zicsr",    "ilp32",  "isa/rv32ui/add.S"),
    ("rv32ui-p-lw",      32, "rv32imac_zicsr",    "ilp32",  "isa/rv32ui/lw.S"),
    ("rv32um-p-mul",     32, "rv32imac_zicsr",    "ilp32",  "isa/rv32um/mul.S"),
    ("rv32um-p-div",     32, "rv32imac_zicsr",    "ilp32",  "isa/rv32um/div.S"),
    ("rv32ua-p-amoadd",  32, "rv32imac_zicsr",    "ilp32",  "isa/rv32ua/amoadd_w.S"),
    ("rv32ua-p-lrsc",    32, "rv32imac_zicsr",    "ilp32",  "isa/rv32ua/lrsc.S"),
    ("rv32uc-p-rvc",     32, "rv32imac_zicsr",    "ilp32",  "isa/rv32uc/rvc.S"),
    ("rv64ui-p-add",     64, "rv64imafdc_zicsr",  "lp64d",  "isa/rv64ui/add.S"),
    ("rv64ui-p-ld",      64, "rv64imafdc_zicsr",  "lp64d",  "isa/rv64ui/ld.S"),
    ("rv64um-p-mul",     64, "rv64imafdc_zicsr",  "lp64d",  "isa/rv64um/mul.S"),
    ("rv64um-p-divw",    64, "rv64imafdc_zicsr",  "lp64d",  "isa/rv64um/divw.S"),
    ("rv64ua-p-amoadd",  64, "rv64imafdc_zicsr",  "lp64d",  "isa/rv64ua/amoadd_d.S"),
    ("rv64ua-p-lrsc",    64, "rv64imafdc_zicsr",  "lp64d",  "isa/rv64ua/lrsc.S"),
    ("rv64uc-p-rvc",     64, "rv64imafdc_zicsr",  "lp64d",  "isa/rv64uc/rvc.S"),
    ("rv64uf-p-fadd",    64, "rv64imafdc_zicsr",  "lp64d",  "isa/rv64uf/fadd.S"),
    ("rv64ud-p-fadd",    64, "rv64imafdc_zicsr",  "lp64d",  "isa/rv64ud/fadd.S"),
]


def main() -> int:
    rvt = find_or_clone_riscv_tests()
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)

    gcc = shutil.which("riscv64-unknown-elf-gcc") or shutil.which("riscv64-linux-gnu-gcc")
    assert gcc, "Missing riscv64-unknown-elf-gcc or riscv64-linux-gnu-gcc"

    envs = {32: make_virt_env(BUILD / "env32", 32), 64: make_virt_env(BUILD / "env64", 64)}
    passed = 0
    for name, xlen, march, mabi, rel_src in TESTS:
        src = rvt / rel_src
        assert src.exists(), f"Missing official riscv-test {src}"
        ld, env_dir = envs[xlen]
        elf = BUILD / f"{name}.elf"
        cmd = [
            gcc, f"-march={march}", f"-mabi={mabi}",
            "-static", "-mcmodel=medany", "-fvisibility=hidden", "-nostdlib", "-nostartfiles",
            f"-I{env_dir}", f"-I{rvt / 'env'}", f"-I{rvt / 'isa/macros/scalar'}",
            f"-T{ld}", str(src), "-o", str(elf),
        ]
        subprocess.run(cmd, check=True)
        qbin = f"qemu-system-riscv{xlen}"
        assert shutil.which(qbin), f"Missing {qbin}"
        res = subprocess.run(
            [qbin, "-machine", "virt", "-bios", "none", "-nographic", "-kernel", str(elf)],
            capture_output=True, text=True, timeout=30,
        )
        assert res.returncode == 0, f"{name} FAILED (rc={res.returncode}): {res.stderr}"
        passed += 1
        print(f"[RV-ISA] {name:18s} PASS (QEMU {qbin})", flush=True)

    print(f"ARCH_RV_ISA_PASS: {passed}/{len(TESTS)} official riscv-tests passed (RV32 + RV64)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
