#!/usr/bin/env python3
"""Build & boot genuine Linux-noMMU (CONFIG_MMU=n, ARCH=riscv nommu_virt_defconfig) on QEMU virt."""
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty


def main() -> int:
    cache = pathlib.Path.home() / ".cache/os-cache/linux-nommu"
    cache.mkdir(parents=True, exist_ok=True)
    img = cache / "Image"
    if not img.exists():
        src = cache / "linux"
        if not (src / ".git").exists():
            subprocess.run(["git", "clone", "--depth=1", "https://github.com/torvalds/linux.git", str(src)], check=True)
        env = os.environ.copy()
        env["ARCH"] = "riscv"
        env["CROSS_COMPILE"] = "riscv64-linux-gnu-"
        subprocess.run(["make", "nommu_virt_defconfig"], cwd=src, env=env, check=True)
        subprocess.run(["make", f"-j{os.cpu_count() or 4}", "Image"], cwd=src, env=env, check=True)
        (src / "arch/riscv/boot/Image").replace(img)

    def interact(fd: int, data: bytes, st: dict) -> bool:
        return b"Linux version" in data and (b"NOMMU" in data or b"nommu" in data or b"VFS:" in data)

    _, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-m", "128M", "-nographic",
        "-bios", "none", "-kernel", str(img),
        "-append", "earlycon=uart8250,mmio,0x10000000 console=ttyS0",
    ], timeout=60, interact=interact)
    assert "Linux version" in out
    print("[Linux-noMMU] LINUX_NOMMU_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
