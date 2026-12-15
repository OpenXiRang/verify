#!/usr/bin/env python3
"""Verify Spike multi-hart ISA simulation and gem5 SE execution (plus difftest_gem5 when gem5.opt is present)."""
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "difftest"))
from trace_gem5 import run_gem5_trace


SPIKE_LD = r"""OUTPUT_ARCH("riscv")
ENTRY(_start)
SECTIONS {
  . = 0x80000000;
  .text : { *(.text.init) *(.text*) }
  .data : { *(.data*) }
  .bss : { *(.bss*) }
  .tohost ALIGN(0x1000) : { *(.tohost) }
  _stack_top = . + 0x4000;
  /DISCARD/ : { *(.note*) *(.eh_frame*) *(.riscv.attributes) }
}
"""

SPIKE_ASM = r""".section .text.init
.globl _start
_start:
  csrr t0, mhartid
  bnez t0, secondary
  la sp, _stack_top
  li t1, 1
  la t2, hart_ready
1:
  lw t3, 0(t2)
  beqz t3, 1b
  li t0, 1
  la t1, tohost
  sw t0, 0(t1)
  j .
secondary:
  la t2, hart_ready
  li t3, 1
  sw t3, 0(t2)
2:
  wfi
  j 2b

.section .data
.align 4
hart_ready:
  .word 0

.section .tohost,"aw",@progbits
.align 6
.globl tohost
tohost: .dword 0
.globl fromhost
fromhost: .dword 0
"""

GEM5_SE_C = r"""
int main(void) {
    volatile unsigned int acc = 0;
    for (unsigned int i = 1; i <= 10; i++) acc += i;
    return (acc == 55) ? 0 : 1;
}
"""


def main() -> int:
    work = ROOT / "build/sim_engines"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    spike_bin = shutil.which("spike") or str(pathlib.Path.home() / "tools/spike/bin/spike")
    assert pathlib.Path(spike_bin).exists(), f"spike not found at {spike_bin}"

    (work / "spike.ld").write_text(SPIKE_LD, encoding="utf-8")
    (work / "spike_mp.S").write_text(SPIKE_ASM, encoding="utf-8")
    spike_elf = work / "spike_mp.elf"
    cc = "riscv64-unknown-elf-gcc" if shutil.which("riscv64-unknown-elf-gcc") else "riscv64-linux-gnu-gcc"
    subprocess.run([
        cc, "-march=rv64gc", "-mabi=lp64", "-mcmodel=medany",
        "-nostdlib", "-Wl,-n,--no-warn-rwx-segments",
        "-T", str(work / "spike.ld"), str(work / "spike_mp.S"), "-o", str(spike_elf),
    ], check=True)
    res = subprocess.run([spike_bin, "--isa=rv64gc", "-p2", str(spike_elf)], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, f"spike -p2 failed rc={res.returncode}: {res.stderr}"
    print("[sim_engines] SPIKE_P2_MULTIHART_PASS", flush=True)

    gem5_bin = pathlib.Path.home() / "tools/gem5/build/RISCV/gem5.opt"
    if gem5_bin.exists():
        (work / "gem5_se.c").write_text(GEM5_SE_C, encoding="utf-8")
        gem5_elf = work / "gem5_se.elf"
        subprocess.run([
            cc, "-march=rv32imac", "-mabi=ilp32", "-static", "-nostdlib",
            "-e", "main", str(work / "gem5_se.c"), "-o", str(gem5_elf),
        ], check=True)
        commits = run_gem5_trace(gem5_elf, 0xFFFFFFFF, work / "gem5_run")
        assert len(commits) > 0, "gem5 produced 0 commits"
        print(f"[sim_engines] GEM5_RISCV_SE_PASS commits={len(commits)}", flush=True)
    else:
        print("[sim_engines] GEM5_SKIPPED (gem5.opt not built)", flush=True)

    print("[sim_engines] SIM_ENGINES_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
