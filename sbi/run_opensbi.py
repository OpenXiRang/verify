#!/usr/bin/env python3
"""Verify OpenSBI (impl_id=1) + SBI probe + optional U-Boot dm tree on QEMU 10.2.1 virt."""
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from build_probe import ensure_probe
from qemu_util import run_pty


def main() -> int:
    work = ROOT / "build/sbi"
    probe = ensure_probe(work)
    rc, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-m", "128M", "-nographic",
        "-bios", "default", "-kernel", str(probe),
    ], timeout=30)
    assert "SBI_IMPL=0x00000001" in out, f"Expected OpenSBI impl_id=1, got:\n{out}"
    assert "SBI_PROBE_PASS" in out, f"Missing SBI_PROBE_PASS:\n{out}"
    print("[OpenSBI] SBI_PROBE_PASS (impl_id=1)", flush=True)

    uboot = next((p for p in (
        pathlib.Path("/usr/lib/u-boot/qemu-riscv64_smode/uboot.elf"),
        pathlib.Path("/tmp/os-cache/root/usr/lib/u-boot/qemu-riscv64_smode/uboot.elf"),
    ) if p.exists()), None)
    assert uboot is not None, "u-boot-qemu uboot.elf not found"
    def interact(fd: int, data: bytes, st: dict) -> bool:
        if st["step"] == 0 and b"Hit any key to stop autoboot" in data:
            os.write(fd, b"\n")
            st["step"] = 1
        elif st["step"] == 1 and b"=> " in data:
            os.write(fd, b"version\nbdinfo\ndm tree\nitest 42 == 42 && echo UBOOT_OK && poweroff\n")
            st["step"] = 2
        elif st["step"] == 2 and b"\nUBOOT_OK" in data:
            return False
        return False

    _, uout = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-m", "256M", "-nographic",
        "-bios", "default", "-kernel", str(uboot),
    ], timeout=45, interact=interact)
    assert "U-Boot" in uout and "UBOOT_OK" in uout
    print("[U-Boot] UBOOT_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
