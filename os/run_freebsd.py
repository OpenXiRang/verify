#!/usr/bin/env python3
"""Download and boot official FreeBSD riscv64 VM image on QEMU 10.2.1 virt."""
import lzma
import pathlib
import re
import shutil
import urllib.request
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import download, run_pty


def main() -> int:
    cache = pathlib.Path.home() / ".cache/os-cache/freebsd"
    cache.mkdir(parents=True, exist_ok=True)
    raw_img = cache / "freebsd-riscv64.raw"
    if not raw_img.exists():
        for rel in ("15.1-RELEASE", "15.0-RELEASE", "14.5-RELEASE", "14.4-RELEASE", "14.2-RELEASE"):
            base = f"https://download.freebsd.org/releases/VM-IMAGES/{rel}/riscv64/Latest/"
            try:
                html = urllib.request.urlopen(base, timeout=30).read().decode("utf-8", errors="ignore")
            except Exception:
                continue
            m = re.search(r'href="(FreeBSD-[^"]+-riscv-riscv64(?:-ufs)?\.raw\.xz)"', html)
            if m:
                xz_path = download(base + m.group(1), cache / m.group(1))
                with lzma.open(xz_path, "rb") as src, open(raw_img, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                break
        assert raw_img.exists(), "FreeBSD riscv64 raw.xz not found on download.freebsd.org"

    uboot = next((p for p in (
        pathlib.Path("/usr/lib/u-boot/qemu-riscv64_smode/uboot.elf"),
        pathlib.Path("/tmp/os-cache/root/usr/lib/u-boot/qemu-riscv64_smode/uboot.elf"),
    ) if p.exists()), None)
    assert uboot is not None, "u-boot-qemu required for FreeBSD riscv64"

    def interact(fd: int, data: bytes, st: dict) -> bool:
        return b"FreeBSD" in data and (b"login:" in data or b"virtio_blk" in data or b"Mounting" in data)

    _, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-m", "512M", "-nographic",
        "-bios", "default", "-kernel", str(uboot),
        "-drive", f"file={raw_img},format=raw,if=none,id=hd0",
        "-device", "virtio-blk-device,drive=hd0",
    ], timeout=120, interact=interact)
    assert "FreeBSD" in out
    print("[FreeBSD] FREEBSD_BOOT_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
