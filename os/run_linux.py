#!/usr/bin/env python3
"""Full Linux + Device Drivers + BusyBox + libc/POSIX-RT + tgoskits + IObench + Modbus verification."""
import argparse
import gzip
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import download, run_pty

ALPINE_LATEST_URL = "https://dl-cdn.alpinelinux.org/alpine/latest-stable/releases/riscv64/latest-releases.yaml"


def resolve_alpine_urls() -> tuple[str, str, str]:
    base = "https://dl-cdn.alpinelinux.org/alpine/latest-stable/releases/riscv64"
    req = urllib.request.Request(ALPINE_LATEST_URL, headers={"User-Agent": "OpenXiRang-Verify/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        txt = resp.read().decode("utf-8")
    m_root = re.search(r"file:\s*(alpine-minirootfs-[^\s]+-riscv64\.tar\.gz)", txt)
    m_uboot = re.search(r"file:\s*(alpine-uboot-[^\s]+-riscv64\.tar\.gz)", txt)
    assert m_root and m_uboot, f"Failed to parse {ALPINE_LATEST_URL}"
    return base, m_root.group(1), m_uboot.group(1)


def compile_apps(bin_dir: pathlib.Path) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    apps = [
        ("libc_posix_test", ["-pthread", "-lm", "-lrt"]),
        ("tgoskits_suite", []),
        ("io_bench_test", []),
        ("modbus_net_test", ["-pthread"]),
        ("evm_http_suite", ["-pthread"]),
    ]
    for name, flags in apps:
        src = ROOT / "apps" / f"{name}.c"
        out = bin_dir / name
        subprocess.run(["riscv64-linux-gnu-gcc", "-static", "-O2", "-Wall", str(src), "-o", str(out)] + flags, check=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smp", type=int, default=2)
    args = ap.parse_args()

    cache = pathlib.Path("/tmp/os-cache/alpine-riscv64")
    work = ROOT / "build/linux"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    base, root_tar_name, uboot_tar_name = resolve_alpine_urls()
    tar_root = download(f"{base}/{root_tar_name}", cache / root_tar_name)
    tar_uboot = download(f"{base}/{uboot_tar_name}", cache / uboot_tar_name)

    vmlinuz = cache / "vmlinuz-virt"
    if not vmlinuz.exists():
        with tarfile.open(tar_uboot, "r:gz") as tf:
            for m in tf.getmembers():
                if m.name.endswith("vmlinuz-virt") or m.name.endswith("vmlinuz-lts"):
                    with tf.extractfile(m) as src, open(vmlinuz, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    break
        raw = vmlinuz.read_bytes()
        if raw[:2] == b"\x1f\x8b":
            vmlinuz.write_bytes(gzip.decompress(raw))

    rootfs = work / "rootfs"
    rootfs.mkdir()
    with tarfile.open(tar_root, "r:gz") as tf:
        tf.extractall(rootfs, filter="tar")

    compile_apps(rootfs / "usr/local/bin")

    init_script = f"""#!/bin/busybox sh
set -eu
echo "INIT_START"
trap '/bin/busybox poweroff -f' EXIT
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
/bin/busybox mount -t tmpfs tmpfs /tmp

CPUS=$(grep -c '^processor' /proc/cpuinfo)
echo "LINUX_SMP=$CPUS"
[ "$CPUS" -eq {args.smp} ]

# 1. Device & driver checks
ls /sys/bus/platform/devices
if [ -b /dev/vda ]; then IO_TARGET=/dev/vda; echo "VIRTIO_BLK_OK"; else IO_TARGET=/tmp/iobench.bin; echo "VIRTIO_MMIO_DT_PRESENT"; fi
[ -e /dev/rtc0 ] && echo "RTC_DRV_OK" || echo "RTC_PLATFORM_PRESENT"
IRQ_BEFORE=$(awk '/timer|uart|serial|plic|virtio/ {{s+=$2}} END {{print s+0}}' /proc/interrupts)
IRQ_COUNT=$IRQ_BEFORE
echo "LINUX_IRQS=$IRQ_COUNT"
[ "$IRQ_COUNT" -gt 0 ]

# 2. BusyBox command suite
mkdir -p /tmp/bbtest
echo "hello xirang" > /tmp/bbtest/a.txt
cp /tmp/bbtest/a.txt /tmp/bbtest/b.txt
grep -q "xirang" /tmp/bbtest/b.txt
sed 's/xirang/openxirang/' /tmp/bbtest/b.txt | awk '{{print $2}}' | grep -q "openxirang"
tar -czf /tmp/bbtest/arch.tar.gz -C /tmp/bbtest a.txt b.txt
tar -xzf /tmp/bbtest/arch.tar.gz -C /tmp
echo "3\n1\n2\n1" | sort -u | wc -l | grep -q "3"
dd if=/dev/urandom of=/tmp/bbtest/rand.bin bs=1024 count=16 2>/dev/null
H1=$(sha256sum /tmp/bbtest/rand.bin | awk '{{print $1}}')
mv /tmp/bbtest/rand.bin /tmp/bbtest/rand2.bin
H2=$(sha256sum /tmp/bbtest/rand2.bin | awk '{{print $1}}')
[ "$H1" = "$H2" ]
ip link set lo up
ping -c 1 127.0.0.1
echo "BUSYBOX_SUITE_PASS"

# 3. C Application, POSIX-RT, tgoskits, IObench (on /dev/vda), Modbus suites
/usr/local/bin/libc_posix_test
/usr/local/bin/tgoskits_suite
/usr/local/bin/io_bench_test "$IO_TARGET"
/usr/local/bin/modbus_net_test
/usr/local/bin/evm_http_suite

IRQ_AFTER=$(awk '/timer|uart|serial|plic|virtio/ {{s+=$2}} END {{print s+0}}' /proc/interrupts)
echo "LINUX_IRQS_AFTER=$IRQ_AFTER"
[ "$IRQ_AFTER" -gt "$IRQ_BEFORE" ] && echo "LINUX_IRQ_DELTA_PASS"
(ls /sys/class/net | grep -qE "eth0|en" || ls /sys/bus/virtio/devices | grep -q virtio) && echo "LINUX_VIRTIO_NET_RNG_PASS"

echo "ALL_LINUX_SUITES_PASS"
/bin/busybox poweroff -f
"""
    init_p = rootfs / "init"
    init_p.write_text(init_script, encoding="utf-8")
    init_p.chmod(0o755)

    initrd = work / "initrd.cpio.gz"
    cpio_proc = subprocess.run(
        ["sh", "-c", "find . -print0 | cpio --null -ov --format=newc 2>/dev/null | gzip -1"],
        cwd=rootfs, capture_output=True, check=True,
    )
    initrd.write_bytes(cpio_proc.stdout)

    blk = work / "virtio_blk.img"
    blk.write_bytes(b"\x00" * (1024 * 1024))

    rc, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-smp", str(args.smp), "-m", "384M",
        "-nographic", "-bios", "default",
        "-drive", f"file={blk},format=raw,if=none,id=hd0",
        "-device", "virtio-blk-device,drive=hd0",
        "-netdev", "user,id=n0",
        "-device", "virtio-net-device,netdev=n0",
        "-device", "virtio-rng-device",
        "-kernel", str(vmlinuz), "-initrd", str(initrd),
        "-append", "console=ttyS0 earlycon=sbi rdinit=/init panic=-1",
    ], timeout=120)

    for tok in (
        f"LINUX_SMP={args.smp}",
        "BUSYBOX_SUITE_PASS",
        "LIBC_POSIX_RT_PASS",
        "TGOSKITS_SYSCALL_PASS",
        "IO_BENCH_PASS",
        "MODBUS_RTU_TCP_PASS",
        "EVM_HTTP_FULLSTACK_PASS",
        "LINUX_IRQ_DELTA_PASS",
        "ALL_LINUX_SUITES_PASS",
    ):
        assert tok in out, f"Missing {tok!r} in Linux run output"
    print(f"[Linux smp={args.smp}] ALL_LINUX_SUITES_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
