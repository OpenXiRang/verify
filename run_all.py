#!/usr/bin/env python3
"""Unified CLI runner for OpenXiRang verification suites."""
import argparse
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent

SUITES: dict[str, list[str]] = {
    "vhdl": [sys.executable, str(ROOT / "vhdl/run_vhdl.py")],
    "opensbi": [sys.executable, str(ROOT / "sbi/run_opensbi.py")],
    "rustsbi": [sys.executable, str(ROOT / "sbi/run_rustsbi.py")],
    "kusbi": [sys.executable, str(ROOT / "sbi/run_kusbi.py")],
    "drivers": [sys.executable, str(ROOT / "drivers/run_hw_drivers.py")],
    "linux": [sys.executable, str(ROOT / "os/run_linux.py")],
    "linux_nommu": [sys.executable, str(ROOT / "os/run_linux_nommu.py")],
    "freebsd": [sys.executable, str(ROOT / "os/run_freebsd.py")],
    "freertos": [sys.executable, str(ROOT / "rtos/run_freertos.py")],
    "threadx": [sys.executable, str(ROOT / "rtos/run_threadx.py")],
    "rtthread": [sys.executable, str(ROOT / "rtos/run_rtthread.py")],
    "nuttx": [sys.executable, str(ROOT / "rtos/run_nuttx.py")],
    "zephyr": [sys.executable, str(ROOT / "rtos/run_zephyr.py")],
    "difftest": [sys.executable, str(ROOT / "difftest/difftest.py"), "--engines", "rvcore,spike,qemu"],
    "difftest_gem5": [sys.executable, str(ROOT / "difftest/difftest.py"), "--engines", "rvcore,spike,qemu,gem5"],
    "multiarch": [sys.executable, str(ROOT / "difftest/difftest_multiarch.py")],
    "bench": [sys.executable, str(ROOT / "bench/run_nscscc_perf.py")],
    "lightsss": [sys.executable, str(ROOT / "difftest/run_lightsss.py")],
    "difftest_la": [sys.executable, str(ROOT / "difftest/difftest_loongarch.py")],
    "formal_sim_ip": [sys.executable, str(ROOT / "formal/run_sim_ip_formal.py")],
    "formal_oss_ip": [sys.executable, str(ROOT / "formal/run_oss_ip_formal.py")],
    "formal_soc_ip": [sys.executable, str(ROOT / "formal/run_soc_ip_formal.py")],
    "formal_noc": [sys.executable, str(ROOT / "formal/run_noc_formal.py")],
    "formal_v3_prove": [sys.executable, str(ROOT / "formal/run_v3_prove_formal.py")],
}

PRESETS: dict[str, list[str]] = {
    "fast": [
        "vhdl", "opensbi", "rustsbi", "drivers", "freertos", "threadx",
        "rtthread", "difftest", "multiarch", "lightsss", "difftest_la",
        "formal_sim_ip", "formal_oss_ip", "formal_soc_ip", "formal_noc", "formal_v3_prove",
    ],
    "all": [
        "vhdl", "opensbi", "rustsbi", "drivers", "linux", "linux_nommu", "freebsd",
        "freertos", "threadx", "rtthread", "nuttx", "zephyr",
        "difftest", "multiarch", "bench", "lightsss", "difftest_la",
        "formal_sim_ip", "formal_oss_ip", "formal_soc_ip", "formal_noc", "formal_v3_prove",
    ],
}


def expand_profiles(spec: str) -> list[str]:
    out: list[str] = []
    for tok in (s.strip() for s in spec.split(",") if s.strip()):
        items = PRESETS.get(tok, [tok])
        for item in items:
            if item not in SUITES:
                raise SystemExit(f"Unknown profile: {item} (available: {', '.join(SUITES)})")
            if item not in out:
                out.append(item)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Run OpenXiRang verification profiles.")
    ap.add_argument("--profiles", default="fast", help="Comma-separated profiles or preset (fast, all)")
    args = ap.parse_args()

    selected = expand_profiles(args.profiles)
    for name in selected:
        t0 = time.monotonic()
        print(f"=== [{name}] START ===", flush=True)
        subprocess.run(SUITES[name], check=True)
        dt = time.monotonic() - t0
        print(f"=== [{name}] PASS ({dt:.1f}s) ===", flush=True)
    print(f"ALL_PROFILES_PASS ({len(selected)} suites)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
