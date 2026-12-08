#!/usr/bin/env python3
"""Verify Leo's Kunik-OS/KuSBI booting sbi_probe.bin on QEMU virt."""
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from build_probe import ensure_probe
from qemu_util import download, run_pty


def ensure_kusbi(cache: pathlib.Path) -> pathlib.Path:
    fw = cache / "KuSBI.bin"
    if fw.exists() and fw.stat().st_size > 0:
        return fw
    cache.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        ["gh", "release", "download", "v0.1.0", "-R", "Kunik-OS/KuSBI", "-p", "KuSBI.bin", "-D", str(cache)],
        capture_output=True, text=True,
    )
    if res.returncode == 0 and fw.exists() and fw.stat().st_size > 0:
        return fw
    return download(
        "https://github.com/Kunik-OS/KuSBI/releases/download/v0.1.0/KuSBI.bin",
        fw,
    )


def main() -> int:
    work = ROOT / "build/sbi"
    cache = pathlib.Path("/tmp/os-cache")
    cache.mkdir(parents=True, exist_ok=True)
    probe = ensure_probe(work)
    fw = ensure_kusbi(cache)
    rc, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-m", "128M", "-nographic",
        "-bios", str(fw),
        "-device", f"loader,file={probe},addr=0x80200000",
    ], timeout=45)
    assert "SBI_PROBE_PASS" in out, f"Missing SBI_PROBE_PASS under KuSBI:\n{out}"
    print("[KuSBI] SBI_PROBE_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
