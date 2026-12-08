#!/usr/bin/env python3
"""Verify LightSSS fork-snapshot waveform capture (clean run + fault window recovery)."""
import pathlib
import re
import shutil
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent
BUILD = ROOT.parent / "build/lightsss"


def main() -> int:
    assert shutil.which("verilator"), "verilator not found"
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)

    subprocess.run([
        "verilator", "--cc", "--exe", "--build", "--trace", "-Wall", "-Wno-DECLFILENAME",
        "--Mdir", str(BUILD / "obj"),
        "-I" + str(ROOT),
        "--top-module", "lightsss_dut",
        str(ROOT / "lightsss_dut.sv"),
        str(ROOT / "lightsss_tb.cpp"),
        "-o", str(BUILD / "lightsss_sim"),
    ], check=True)

    sim = str(BUILD / "lightsss_sim")
    clean_vcd = BUILD / "clean_should_not_exist.vcd"
    res_clean = subprocess.run([
        sim, "--cycles", "1000", "--snap-every", "100", "--inject-fault", "0", "--vcd", str(clean_vcd),
    ], capture_output=True, text=True, check=True)
    assert not clean_vcd.exists(), "Clean run unexpectedly produced VCD"
    assert "completed 1000 cycles cleanly" in res_clean.stdout, res_clean.stdout
    print("[LightSSS] LIGHTSSS_CLEAN_PASS", flush=True)

    fault_vcd = BUILD / "fault_snapshot.vcd"
    res_fault = subprocess.run([
        sim, "--cycles", "1000", "--snap-every", "100", "--inject-fault", "520", "--vcd", str(fault_vcd),
    ], capture_output=True, text=True)
    assert res_fault.returncode == 2, f"Expected rc=2 on injected fault, got {res_fault.returncode}: {res_fault.stdout}"
    assert fault_vcd.exists(), "Fault run did not emit snapshot VCD"

    vcd_txt = fault_vcd.read_text(encoding="utf-8", errors="replace")
    assert "$timescale" in vcd_txt and "$enddefinitions" in vcd_txt, "Invalid VCD header"
    times = [int(m.group(1)) for m in re.finditer(r"^#(\d+)$", vcd_txt, re.M)]
    assert times, "No timestamps in snapshot VCD"
    assert times[0] >= 600, f"Snapshot VCD started too early at #{times[0]} (expected >= #600)"
    assert times[-1] >= 1040, f"Snapshot VCD did not reach fault cycle time #1040 (max #{times[-1]})"
    print(f"[LightSSS] snapshot VCD window: #{times[0]}..#{times[-1]} ({len(times)} timestamps)", flush=True)
    print("[LightSSS] LIGHTSSS_FAULT_SNAPSHOT_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
