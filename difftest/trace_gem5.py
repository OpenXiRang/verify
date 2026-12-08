"""Capture exact instruction commit trace from gem5 RISCV (--debug-flags=ExecEnable,ExecPC,ExecResult,ExecRegs)."""
import pathlib
import re
import subprocess


GEM5_CFG = """
import m5
from m5.objects import *
import sys

elf = sys.argv[1]
system = System()
system.clk_domain = SrcClockDomain(clock="1GHz", voltage_domain=VoltageDomain())
system.mem_mode = "timing"
system.mem_ranges = [AddrRange("512MB")]
system.cpu = RiscvTimingSimpleCPU()
system.cpu.isa = [RiscvISA(riscv_profile="RVI20U32", extra_extensions=[])]
system.membus = SystemXBar()
system.cpu.icache_port = system.membus.cpu_side_ports
system.cpu.dcache_port = system.membus.cpu_side_ports
system.cpu.createInterruptController()
system.mem_ctrl = MemCtrl()
system.mem_ctrl.dram = DDR3_1600_8x8(range=system.mem_ranges[0])
system.mem_ctrl.port = system.membus.mem_side_ports
system.system_port = system.membus.cpu_side_ports
system.workload = SEWorkload.init_compatible(elf)
process = Process()
process.cmd = [elf]
system.cpu.workload = process
system.cpu.createThreads()
root = Root(full_system=False, system=system)
m5.instantiate()
m5.simulate(6000000)
"""


def run_gem5_trace(elf: pathlib.Path, halt_pc: int, work: pathlib.Path) -> list[dict]:
    gem5 = pathlib.Path.home() / "tools/gem5/build/RISCV/gem5.opt"
    if not gem5.exists():
        raise FileNotFoundError(f"gem5 not built yet at {gem5}")
    work.mkdir(parents=True, exist_ok=True)
    cfg = work / "gem5_se.py"
    cfg.write_text(GEM5_CFG, encoding="utf-8")
    res = subprocess.run(
        [
            str(gem5), "-d", str(work / "m5out"),
            "--debug-flags=Exec",
            str(cfg), str(elf),
        ],
        capture_output=True, text=True, timeout=60,
    )
    assert res.returncode == 0, f"gem5 failed rc={res.returncode}:\n{res.stderr}"
    commits = []
    for line in res.stdout.splitlines():
        m = re.search(r"0x([0-9a-f]+)\s+@[^:]+:\s+.*?:\s+(?:IntAlu|MemRead|MemWrite|IntMult|IntDiv)\b(.*)", line)
        if m:
            pc = int(m.group(1), 16)
            if pc == halt_pc:
                break
            tail = m.group(2)
            md = re.search(r"D=0x([0-9a-f]+)", tail)
            entry = {"pc": pc}
            if md and "MemWrite" not in line:
                entry["wdata"] = int(md.group(1), 16) & 0xFFFFFFFF
            commits.append(entry)
    if not commits:
        print("GEM5_RAW_SAMPLE:\n" + "\n".join(res.stdout.splitlines()[:15]), flush=True)
    return commits
