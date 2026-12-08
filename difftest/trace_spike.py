"""Capture exact instruction commit trace from RISC-V Spike (--log-commits)."""
import pathlib
import re
import subprocess


def run_spike_trace(elf: pathlib.Path, halt_pc: int) -> list[dict]:
    spike = pathlib.Path.home() / "tools/spike/bin/spike"
    assert spike.exists(), f"Missing {spike}"
    res = subprocess.run(
        [str(spike), "--isa=rv32im_zicsr_zifencei", "-m0x80000000:0x10000", "-l", "--log-commits", str(elf)],
        capture_output=True, text=True, timeout=30,
    )
    assert res.returncode == 0, f"Spike failed rc={res.returncode}:\n{res.stderr}"

    commits = []
    for line in res.stderr.splitlines():
        m = re.match(r"^core\s+0:\s+\d+\s+0x([0-9a-f]+)\s+\(0x([0-9a-f]+)\)(.*)$", line.strip())
        if not m:
            continue
        pc = int(m.group(1), 16)
        if pc < 0x80000000:
            continue
        if pc == halt_pc:
            break
        insn = int(m.group(2), 16)
        rest = m.group(3)
        rm = re.search(r"\bx\s*(\d+)\s+0x([0-9a-f]+)", rest)
        rd = int(rm.group(1)) if rm else 0
        wdata = int(rm.group(2), 16) & 0xFFFFFFFF if rm else 0
        commits.append({"pc": pc, "insn": insn, "rd": rd, "wdata": wdata})
    return commits
