#!/usr/bin/env python3
"""Run bare-metal RISC-V driver self-tests on QEMU virt."""
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty


def main() -> int:
    work = ROOT / "build/drivers"
    work.mkdir(parents=True, exist_ok=True)
    elf = work / "bare_drv.elf"
    subprocess.run([
        "riscv64-unknown-elf-gcc", "-ffreestanding", "-mcmodel=medany", "-march=rv64imac_zicsr", "-mabi=lp64",
        "-nostdlib", "-static", "-O2", "-Wl,-T," + str(HERE / "bare_drv.ld"),
        str(HERE / "bare_drv.S"), str(HERE / "bare_drv.c"), "-o", str(elf),
    ], check=True)
    rc, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-m", "128M", "-nographic",
        "-bios", "none", "-device", "virtio-rng-device", "-kernel", str(elf),
    ], timeout=30)
    assert rc == 0, f"QEMU exited with {rc}"
    for tok in ("DRV_CLINT_PASS", "DRV_PLIC_PASS", "DRV_PLIC_UART_IRQ_PASS", "DRV_GRTC_PASS", "DRV_FWCFG_PASS", "DRV_VIRTIO_PASS", "DRV_VIRTIO_HANDSHAKE_PASS", "ALL_BARE_DRIVERS_PASS"):
        assert tok in out, f"Missing {tok!r}:\n{out}"
    print("[Drivers] ALL_BARE_DRIVERS_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
