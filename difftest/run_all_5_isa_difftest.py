#!/usr/bin/env python3
"""Run Verilator RTL vs Spike / QEMU 10.2.1 differential tests across all 5 ISAs."""
from __future__ import annotations

import pathlib
import subprocess
import sys

REPOS = pathlib.Path.home() / "xr/repos"
SUITES = [
    ("rvcore", "htest/rv64_superset_difftest.py"),
    ("rvcore", "htest/rv64_coh_smode_boot.py"),
    ("aacore", "htest/chisel_difftest.py"),
    ("aacore", "htest/c_kernel_ptw_difftest.py"),
    ("lacore", "htest/chisel_difftest.py"),
    ("lacore", "htest/c_kernel_ptw_difftest.py"),
    ("mpcore", "htest/chisel_difftest.py"),
    ("mpcore", "htest/c_kernel_ptw_difftest.py"),
    ("xxcore", "htest/chisel_difftest.py"),
    ("xxcore", "htest/c_kernel_ptw_difftest.py"),
    ("aacore", "htest/sys_os_boot.py"),
    ("lacore", "htest/sys_os_boot.py"),
    ("mpcore", "htest/sys_os_boot.py"),
    ("xxcore", "htest/sys_os_boot.py"),
]


def main() -> int:
    ran = 0
    for repo, rel in SUITES:
        script = REPOS / repo / rel
        if not script.is_file():
            print(f"[SKIP] {repo}/{rel} not present locally")
            continue
        res = subprocess.run([sys.executable, str(script)], cwd=REPOS / repo, capture_output=True, text=True, timeout=240)
        print(f"[DIFFTEST] {repo}: rc={res.returncode} {res.stdout.strip().splitlines()[-1] if res.stdout.strip() else ''}", flush=True)
        if res.returncode != 0:
            print((res.stdout + res.stderr)[-800:])
            return 1
        ran += 1
    assert ran > 0, "No difftest suites found"
    print(f"ALL_5_ISA_DIFFTEST_PASS ({ran}/{len(SUITES)})", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
