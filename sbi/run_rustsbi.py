#!/usr/bin/env python3
"""Verify RustSBI (impl_id=4) booting sbi_probe.bin on QEMU virt."""
import os
import pathlib
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from build_probe import ensure_probe
from qemu_util import download, run_pty


def ensure_rustsbi(cache: pathlib.Path) -> pathlib.Path:
    fw = cache / "rustsbi-qemu.bin"
    if fw.exists() and fw.stat().st_size > 0:
        return fw
    zip_path = download(
        "https://github.com/rustsbi/rustsbi-qemu/releases/download/v0.1.1/rustsbi-qemu-release.zip",
        cache / "rustsbi-qemu-release.zip",
    )
    with zipfile.ZipFile(zip_path) as zf:
        zf.extract("rustsbi-qemu.bin", cache)
    return fw


def main() -> int:
    work = ROOT / "build/sbi"
    cache = pathlib.Path("/tmp/os-cache")
    cache.mkdir(parents=True, exist_ok=True)
    probe = ensure_probe(work)
    fw = ensure_rustsbi(cache)
    rc, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-m", "128M", "-nographic",
        "-bios", str(fw),
        "-device", f"loader,file={probe},addr=0x80200000",
    ], timeout=45)
    assert "SBI_IMPL=0x00000004" in out, f"Expected RustSBI impl_id=4, got:\n{out}"
    assert "SBI_PROBE_PASS" in out, f"Missing SBI_PROBE_PASS:\n{out}"
    print("[RustSBI] SBI_PROBE_PASS (impl_id=4)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
