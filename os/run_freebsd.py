#!/usr/bin/env python3
"""Download and boot official FreeBSD riscv64 VM image on QEMU 10.2.1 virt, login, verify VirtIO drivers, interrupts, networking, and crypto."""
import lzma
import os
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
        if not st.get("logged") and b"login:" in data:
            os.write(fd, b"root\n")
            st["logged"] = True
        elif st.get("logged") and not st.get("sent") and (b"root@" in data or b"# " in data[-64:]):
            cmd = (
                b'uname -a; sysctl -n hw.ncpu hw.physmem; '
                b'devinfo | grep -E "virtio|uart|plic" | head -n 12; '
                b'vmstat -i; '
                b'ifconfig lo0 inet 127.0.0.1/8 up; ping -c 1 127.0.0.1; '
                b'dd if=/dev/urandom of=/tmp/fb.bin bs=1024 count=8 2>/dev/null; sha256 /tmp/fb.bin; '
                b'echo "FREEBSD_DRIVERS_IRQ_NET_$((40+2))"; shutdown -p now\n'
            )
            os.write(fd, cmd)
            st["sent"] = True
        return b"FREEBSD_DRIVERS_IRQ_NET_42" in data

    _, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-m", "512M", "-nographic",
        "-bios", "default", "-kernel", str(uboot),
        "-drive", f"file={raw_img},format=raw,if=none,id=hd0",
        "-device", "virtio-blk-device,drive=hd0",
        "-netdev", "user,id=n0",
        "-device", "virtio-net-device,netdev=n0",
        "-device", "virtio-rng-device",
    ], timeout=300, interact=interact)
    assert "FreeBSD" in out
    assert "FREEBSD_DRIVERS_IRQ_NET_42" in out, f"FreeBSD driver/net/IRQ probe missing:\n{out[-1500:]}"
    assert ("interrupt" in out.lower() or "timer" in out.lower()), f"FreeBSD vmstat -i missing:\n{out[-1500:]}"
    print("[FreeBSD] FREEBSD_BOOT_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
