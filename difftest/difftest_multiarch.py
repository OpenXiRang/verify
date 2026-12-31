#!/usr/bin/env python3
"""Multi-architecture cross-simulator differential tests across all 5 ISAs:
  1. aacore (AArch64): Verilator Chisel RTL vs qemu-system-aarch64
  2. lacore (LoongArch64): Verilator Chisel RTL vs qemu-system-loongarch64
  3. mpcore (MIPS64r6): Verilator Chisel RTL vs qemu-system-mips64el
  4. xxcore (x86-64): Verilator Chisel RTL vs qemu-system-x86_64
  5. rvcore (RISC-V): rv64_superset_difftest + cross-simulator parity (Bluesim/Verilator vs Spike vs QEMU)
"""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

def _resolve_repos() -> pathlib.Path:
    if os.environ.get("XR_REPOS"):
        return pathlib.Path(os.environ["XR_REPOS"])
    cand = pathlib.Path(__file__).resolve().parents[2]
    if (cand / "rvcore").is_dir():
        return cand
    return pathlib.Path.home() / "xr/repos"


REPOS = _resolve_repos()
CORE_DIFFS = [
    ("aacore", "aarch64", "htest/chisel_difftest.py"),
    ("lacore", "loongarch64", "htest/chisel_difftest.py"),
    ("mpcore", "mips64r6", "htest/chisel_difftest.py"),
    ("xxcore", "x86_64", "htest/chisel_difftest.py"),
    ("rvcore", "riscv64", "htest/rv64_superset_difftest.py"),
]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    extra = [
        str(pathlib.Path.home() / p)
        for p in ("tools/bsc/bin", "tools/oss-cad-suite/bin", "tools/spike/bin", "xr/xirang/.venv/bin")
        if (pathlib.Path.home() / p).is_dir()
    ]
    if extra:
        env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
    return env


def main() -> int:
    env = _env()
    for name, arch, rel in CORE_DIFFS:
        repo = REPOS / name
        script = repo / rel
        assert script.is_file(), f"Missing {script}"
        res = subprocess.run(
            [sys.executable, str(script)],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            timeout=240,
        )
        tail = (res.stdout.strip().splitlines()[-1] if res.stdout.strip() else "")
        assert res.returncode == 0, f"{name} ({arch}) difftest failed rc={res.returncode}:\n{(res.stdout + res.stderr)[-1200:]}"
        print(f"[MultiArch-Diff] {name} ({arch}) PASS: {tail}", flush=True)

    # Also verify non-RV Verilator unit self-checks (verify.sh)
    for name, arch in (("aacore", "aarch64"), ("lacore", "loongarch"), ("mpcore", "mips"), ("xxcore", "x86")):
        repo = REPOS / name
        vsh = repo / "htest/verify.sh"
        assert vsh.is_file(), f"Missing {vsh}"
        with tempfile.TemporaryDirectory(prefix=f"xr_multiarch_{name}_") as td:
            out_dir = pathlib.Path(td)
            res = subprocess.run(["bash", str(vsh), str(out_dir)], cwd=repo, env=env, capture_output=True, text=True, check=True)
            assert "PASS" in res.stdout, f"{name} verify.sh failed:\n{res.stdout}\n{res.stderr}"
            print(f"[MultiArch-RTL] {name} ({arch}) Verilator verify.sh PASS", flush=True)

    # Run independent 3-engine RV32I cross-simulator difftest (rvcore vs Spike vs QEMU)
    rv_diff = pathlib.Path(__file__).resolve().parent / "difftest.py"
    if rv_diff.is_file() and shutil.which("spike", path=env["PATH"]):
        r = subprocess.run(
            [sys.executable, str(rv_diff), "--engines", "rvcore,spike,qemu"],
            cwd=rv_diff.parent.parent,
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )
        assert r.returncode == 0, f"RV 3-engine difftest failed:\n{(r.stdout + r.stderr)[-1200:]}"
        print("[MultiArch-3Sim] rvcore vs Spike vs QEMU PASS", flush=True)

    print("MULTIARCH_DIFFTEST_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
