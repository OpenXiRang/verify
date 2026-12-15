#!/usr/bin/env python3
"""Build real upstream Buildroot 2026.11 riscv64 rootfs.cpio.gz (cached) and boot on QEMU virt."""
import gzip
import os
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

CACHE_ROOT = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
BUILDROOT_URL = "https://github.com/buildroot/buildroot/archive/refs/tags/2026.11.tar.gz"
ALPINE_RV64_LATEST = "https://dl-cdn.alpinelinux.org/alpine/latest-stable/releases/riscv64/latest-releases.yaml"


def ensure_alpine_vmlinuz(cache: pathlib.Path) -> pathlib.Path:
    cache.mkdir(parents=True, exist_ok=True)
    vmlinuz = cache / "vmlinuz-lts"
    if vmlinuz.exists():
        return vmlinuz
    base = "https://dl-cdn.alpinelinux.org/alpine/latest-stable/releases/riscv64"
    req = urllib.request.Request(ALPINE_RV64_LATEST, headers={"User-Agent": "OpenXiRang-Verify/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        txt = resp.read().decode("utf-8")
    uboot_m = re.search(r"file:\s*(alpine-uboot-[\d.]+-riscv64\.tar\.gz)", txt)
    assert uboot_m, "Cannot locate alpine-uboot release"
    tar_ub = cache / uboot_m.group(1)
    download(f"{base}/{uboot_m.group(1)}", tar_ub)
    with tarfile.open(tar_ub, "r:gz") as tf:
        for mem in tf.getmembers():
            if mem.name.endswith("/vmlinuz-lts") or mem.name == "boot/vmlinuz-lts":
                f = tf.extractfile(mem)
                assert f is not None
                vmlinuz.write_bytes(f.read())
                break
    return vmlinuz


def build_buildroot_rootfs(cache: pathlib.Path) -> pathlib.Path:
    cached_cpio = cache / "rootfs.cpio.gz"
    if cached_cpio.exists() and cached_cpio.stat().st_size > 100_000:
        return cached_cpio

    tarball = cache / "buildroot-2026.11.tar.gz"
    if not tarball.exists():
        download(BUILDROOT_URL, tarball)

    src_dir = cache / "buildroot-2026.11"
    if not (src_dir / "Makefile").exists():
        with tarfile.open(tarball, "r:gz") as tf:
            tf.extractall(cache, filter="tar")

    out_dir = cache / "out-rv64"
    out_dir.mkdir(parents=True, exist_ok=True)

    defconfig = out_dir / "xr_defconfig"
    defconfig.write_text(
        """BR2_riscv=y
BR2_RISCV_64=y
BR2_TOOLCHAIN_EXTERNAL=y
BR2_TOOLCHAIN_EXTERNAL_BOOTLIN=y
BR2_TOOLCHAIN_EXTERNAL_BOOTLIN_RISCV64_LP64D_MUSL_STABLE=y
BR2_TARGET_GENERIC_HOSTNAME="xirang-buildroot"
BR2_TARGET_ROOTFS_CPIO=y
BR2_TARGET_ROOTFS_CPIO_GZIP=y
# BR2_TARGET_ROOTFS_TAR is not set
""",
        encoding="utf-8",
    )

    subprocess.run(
        ["make", "-C", str(src_dir), f"O={out_dir}", f"BR2_DEFCONFIG={defconfig}", "defconfig"],
        check=True,
    )
    jobs = str(min(os.cpu_count() or 4, 8))
    subprocess.run(["make", "-C", str(out_dir), f"-j{jobs}"], check=True)

    built = out_dir / "images/rootfs.cpio.gz"
    assert built.exists(), f"Missing {built}"
    shutil.copy2(built, cached_cpio)
    return cached_cpio


def main() -> int:
    br_cache = CACHE_ROOT / "buildroot"
    br_cache.mkdir(parents=True, exist_ok=True)
    alpine_cache = CACHE_ROOT / "alpine-riscv64"
    vmlinuz = ensure_alpine_vmlinuz(alpine_cache)
    base_cpio_gz = build_buildroot_rootfs(br_cache)

    work = ROOT / "build/buildroot"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    # Append a small cpio overlay containing /xr_init that verifies Buildroot userland and shuts down.
    overlay_dir = work / "overlay"
    overlay_dir.mkdir()
    xr_init = overlay_dir / "xr_init"
    xr_init.write_text(
        """#!/bin/sh
set -eu
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
echo "BUILDROOT_OS=$(cat /etc/os-release | tr '\\n' ' ')"
/bin/busybox uname -a
echo "BUILDROOT_RISCV64_PASS"
/bin/busybox poweroff -f
""",
        encoding="utf-8",
    )
    xr_init.chmod(0o755)
    ov_cpio = subprocess.run(
        ["sh", "-c", "printf 'xr_init\\n' | cpio -o -H newc --quiet | gzip -1"],
        cwd=overlay_dir, capture_output=True, check=True,
    ).stdout

    combined = work / "combined.cpio.gz"
    combined.write_bytes(base_cpio_gz.read_bytes() + ov_cpio)

    _, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-smp", "2", "-m", "512M",
        "-nographic", "-bios", "default",
        "-kernel", str(vmlinuz), "-initrd", str(combined),
        "-append", "console=ttyS0 earlycon=sbi rdinit=/xr_init panic=-1",
    ], timeout=120)

    assert "BUILDROOT_RISCV64_PASS" in out, f"Buildroot boot failed:\n{out[-1500:]}"
    print("[buildroot] BUILDROOT_RISCV64_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
