#!/usr/bin/env python3
"""Verify Linux system capabilities: single/multi-thread, pthread, multi-process, ptrace, eBPF, and real swap."""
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


def ensure_alpine_riscv64(cache: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    cache.mkdir(parents=True, exist_ok=True)
    vmlinuz = cache / "vmlinuz-virt"
    existing_root = sorted(cache.glob("alpine-minirootfs-*-riscv64.tar.gz"))
    existing_uboot = sorted(cache.glob("alpine-uboot-*-riscv64.tar.gz"))
    if vmlinuz.exists() and existing_root:
        return vmlinuz, existing_root[-1]
    base = "https://dl-cdn.alpinelinux.org/alpine/latest-stable/releases/riscv64"
    req = urllib.request.Request(ALPINE_LATEST_URL, headers={"User-Agent": "OpenXiRang-Verify/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        txt = resp.read().decode("utf-8")
    m_root = re.search(r"file:\s*(alpine-minirootfs-[^\s]+-riscv64\.tar\.gz)", txt)
    m_uboot = re.search(r"file:\s*(alpine-uboot-[^\s]+-riscv64\.tar\.gz)", txt)
    assert m_root and m_uboot, f"Failed to parse {ALPINE_LATEST_URL}"
    tar_root = download(f"{base}/{m_root.group(1)}", cache / m_root.group(1))
    tar_uboot = download(f"{base}/{m_uboot.group(1)}", cache / m_uboot.group(1))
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
    return vmlinuz, tar_root


def ensure_alpine_initramfs_mods(cache: pathlib.Path) -> pathlib.Path:
    mods_dir = cache / "initramfs_mods"
    if mods_dir.exists() and any(mods_dir.iterdir()):
        return mods_dir
    tar_uboot = sorted(cache.glob("alpine-uboot-*-riscv64.tar.gz"))[-1]
    mods_dir.mkdir(parents=True, exist_ok=True)
    initramfs_gz = cache / "initramfs-lts"
    if not initramfs_gz.exists():
        with tarfile.open(tar_uboot, "r:gz") as tf:
            for m in tf.getmembers():
                if m.name.endswith("initramfs-lts"):
                    with tf.extractfile(m) as src, open(initramfs_gz, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    break
    subprocess.run(
        ["sh", "-c", f"zcat '{initramfs_gz}' | cpio -idmu --quiet 'usr/lib/modules/*'"],
        cwd=mods_dir, check=True,
    )
    return mods_dir


def main() -> int:
    cache = pathlib.Path("/tmp/os-cache/alpine-riscv64")
    vmlinuz, tar_root = ensure_alpine_riscv64(cache)
    mods_dir = ensure_alpine_initramfs_mods(cache)

    work = ROOT / "build/sys_caps"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    rootfs = work / "rootfs"
    rootfs.mkdir()
    with tarfile.open(tar_root, "r:gz") as tf:
        tf.extractall(rootfs, filter="tar")
    xr_mods = rootfs / "usr/lib/xr_mods"
    xr_mods.mkdir(parents=True, exist_ok=True)
    for ko in ("virtio.ko", "virtio_ring.ko", "virtio_mmio.ko", "virtio_blk.ko"):
        matches = list(mods_dir.rglob(ko))
        assert matches, f"Missing {ko} in {mods_dir}"
        shutil.copy2(matches[0], xr_mods / ko)

    bin_dir = rootfs / "usr/local/bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "riscv64-linux-gnu-gcc", "-static", "-O2", "-Wall", "-pthread",
        str(ROOT / "apps/sys_cap_test.c"), "-o", str(bin_dir / "sys_cap_test"),
    ], check=True)
    subprocess.run([
        "riscv64-linux-gnu-gcc", "-static", "-O2", "-Wall",
        str(ROOT / "apps/swap_stress.c"), "-o", str(bin_dir / "swap_stress"),
    ], check=True)

    init_script = """#!/bin/busybox sh
set -eu
trap '/bin/busybox poweroff -f' EXIT
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
/bin/busybox mount -t tmpfs -o size=32M tmpfs /tmp

for m in virtio_ring.ko virtio.ko virtio_mmio.ko virtio_blk.ko; do
  insmod "/usr/lib/xr_mods/$m"
done
i=0
while [ ! -b /dev/vda ] && [ "$i" -lt 20 ]; do
  sleep 0.1
  i=$((i + 1))
done
/bin/busybox mkswap /dev/vda
/bin/busybox swapon /dev/vda
grep -q "/dev/vda" /proc/swaps

/usr/local/bin/sys_cap_test
/usr/local/bin/swap_stress
echo "ALL_SYS_CAPS_VERIFIED"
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

    swap_disk = work / "swap.img"
    with open(swap_disk, "wb") as f:
        f.truncate(128 * 1024 * 1024)

    _, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-smp", "4", "-m", "192M",
        "-nographic", "-bios", "default",
        "-drive", f"file={swap_disk},format=raw,if=none,id=hd0",
        "-device", "virtio-blk-device,drive=hd0",
        "-kernel", str(vmlinuz), "-initrd", str(initrd),
        "-append", "console=ttyS0 earlycon=sbi rdinit=/init panic=-1",
    ], timeout=180)

    for tok in (
        "SYS_CAP_SINGLE_PASS",
        "SYS_CAP_PTHREAD_PASS cpus=4",
        "SYS_CAP_MULTIPROC_PASS",
        "SYS_CAP_PTRACE_PASS",
        "SYS_CAP_EBPF_PASS",
        "SYS_CAPS_ALL_PASS",
        "SWAP_PRESSURE_PASS",
        "ALL_SYS_CAPS_VERIFIED",
    ):
        assert tok in out, f"Missing {tok!r} in sys_caps output"
    print("[sys_caps] ALL_SYS_CAPS_VERIFIED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
