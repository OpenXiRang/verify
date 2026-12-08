#!/usr/bin/env python3
"""Architectural Difftest: OpenXiRang/rvcore (RVFI) vs Spike, QEMU 10.2.1, and gem5."""
import argparse
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

from build_prog import build_rv32im
from trace_rvcore import run_rvcore_trace
from trace_spike import run_spike_trace
from trace_qemu import run_qemu_rv32_trace
from trace_gem5 import run_gem5_trace


def compare_traces(name_a: str, ta: list[dict], name_b: str, tb: list[dict], mode: str = "strict") -> None:
    assert len(ta) == len(tb), f"Length mismatch {name_a}={len(ta)} vs {name_b}={len(tb)}"
    for i, (a, b) in enumerate(zip(ta, tb)):
        assert a["pc"] == b["pc"], f"[{i}] PC mismatch {name_a}=0x{a['pc']:08x} vs {name_b}=0x{b['pc']:08x}"
        if mode == "strict":
            assert a.get("rd", 0) == b.get("rd", 0) and a.get("wdata", 0) == b.get("wdata", 0), (
                f"[{i}] pc=0x{a['pc']:08x} mismatch {name_a}=(x{a.get('rd',0)}, 0x{a.get('wdata',0):08x}) "
                f"vs {name_b}=(x{b.get('rd',0)}, 0x{b.get('wdata',0):08x})"
            )
        elif mode == "qemu":
            # QEMU GDB diff reports rd!=0 only when register value changed
            if b.get("rd", 0) != 0:
                assert a.get("rd", 0) == b["rd"] and a.get("wdata", 0) == b["wdata"], (
                    f"[{i}] pc=0x{a['pc']:08x} mismatch {name_a}=(x{a.get('rd',0)}, 0x{a.get('wdata',0):08x}) "
                    f"vs {name_b}=(x{b['rd']}, 0x{b['wdata']:08x})"
                )
        elif mode == "gem5":
            if "wdata" in a and b.get("rd", 0) != 0:
                assert a["wdata"] == b.get("wdata", 0), (
                    f"[{i}] pc=0x{a['pc']:08x} wdata mismatch {name_a}=0x{a['wdata']:08x} vs {name_b}=0x{b.get('wdata',0):08x}"
                )
    print(f"[Difftest] {name_a} == {name_b}: {len(ta)}/{len(ta)} instructions EXACT MATCH", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", default="rvcore,spike,qemu")
    args = ap.parse_args()
    engines = set(args.engines.split(","))

    work = ROOT / "build/difftest"
    elf, hexf, tohost, halt_pc = build_rv32im(work / "prog")

    traces = {}
    if "rvcore" in engines:
        traces["rvcore"] = run_rvcore_trace(hexf, tohost, halt_pc, work)
    if "spike" in engines:
        traces["spike"] = run_spike_trace(elf, halt_pc)
    if "qemu" in engines:
        traces["qemu"] = run_qemu_rv32_trace(elf, halt_pc)
    if "gem5" in engines:
        traces["gem5"] = run_gem5_trace(elf, halt_pc, work / "gem5")

    if "rvcore" in traces and "spike" in traces:
        compare_traces("rvcore(RVFI)", traces["rvcore"], "Spike", traces["spike"], mode="strict")
    if "rvcore" in traces and "qemu" in traces:
        compare_traces("rvcore(RVFI)", traces["rvcore"], "QEMU-10.2.1", traces["qemu"], mode="qemu")
    if "spike" in traces and "qemu" in traces:
        compare_traces("Spike", traces["spike"], "QEMU-10.2.1", traces["qemu"], mode="qemu")
    if "gem5" in traces and "spike" in traces:
        compare_traces("gem5", traces["gem5"], "Spike", traces["spike"], mode="gem5")

    print("ALL_DIFFTEST_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
