#!/usr/bin/env python3
"""Build/cache upstream QEMU 11.1.4 (riscv64 + riscv32) and verify OpenSBI + sbi_probe boot."""
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "sbi"))
from build_probe import ensure_probe
from qemu_util import download, run_pty

CACHE_ROOT = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
QEMU11_URL = "https://download.qemu.org/qemu-11.1.4.tar.xz"


def ensure_qemu11(cache: pathlib.Path) -> pathlib.Path:
    install_dir = cache / "install"
    bin_rv64 = install_dir / "bin/qemu-system-riscv64"
    if bin_rv64.exists():
        return bin_rv64

    tarball = cache / "qemu-11.1.4.tar.xz"
    if not tarball.exists():
        download(QEMU11_URL, tarball)

    src_dir = cache / "qemu-11.1.4"
    if not (src_dir / "configure").exists():
        with tarfile.open(tarball, "r:xz") as tf:
            tf.extractall(cache, filter="tar")

    bld_dir = cache / "build"
    bld_dir.mkdir(parents=True, exist_ok=True)
    if not (bld_dir / "build.ninja").exists():
        subprocess.run([
            str(src_dir / "configure"),
            f"--prefix={install_dir}",
            "--target-list=riscv64-softmmu,riscv32-softmmu",
            "--disable-docs",
            "--disable-gtk",
            "--disable-sdl",
            "--disable-vnc",
            "--disable-spice",
            "--disable-user",
        ], cwd=bld_dir, check=True)

    jobs = str(min(os.cpu_count() or 4, 8))
    subprocess.run(["ninja", "-C", str(bld_dir), f"-j{jobs}"], check=True)
    subprocess.run(["ninja", "-C", str(bld_dir), "install"], check=True)
    assert bin_rv64.exists(), f"Missing built {bin_rv64}"
    return bin_rv64


def main() -> int:
    cache = CACHE_ROOT / "qemu11"
    cache.mkdir(parents=True, exist_ok=True)
    qemu11 = ensure_qemu11(cache)

    ver = subprocess.check_output([str(qemu11), "--version"], text=True).strip()
    assert "11.1.4" in ver or "version 11." in ver, f"Unexpected QEMU version: {ver}"
    print(f"[qemu11] {ver}", flush=True)

    probe = ensure_probe(ROOT / "build/qemu11/probe")
    _, out = run_pty([
        str(qemu11), "-M", "virt", "-m", "128M", "-nographic",
        "-bios", "default", "-kernel", str(probe),
    ], timeout=60)
    assert "SBI_PROBE_PASS" in out, f"QEMU 11 sbi_probe failed:\n{out}"
    print("[qemu11] QEMU11_VERIFIED_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
