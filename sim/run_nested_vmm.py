#!/usr/bin/env python3
"""Verify nested VMM (OS-on-OS): outer x86_64 Linux guest running inner qemu-system-riscv64 booting OpenSBI + sbi_probe."""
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
sys.path.insert(0, str(ROOT / "sbi"))
from build_probe import ensure_probe
from qemu_util import download, run_pty

ALPINE_X64_LATEST = "https://dl-cdn.alpinelinux.org/alpine/latest-stable/releases/x86_64/latest-releases.yaml"


def ensure_alpine_x64(cache: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    cache.mkdir(parents=True, exist_ok=True)
    vmlinuz = cache / "vmlinuz-virt"
    existing_root = sorted(cache.glob("alpine-minirootfs-*-x86_64.tar.gz"))
    if vmlinuz.exists() and existing_root:
        return vmlinuz, existing_root[-1]
    base = "https://dl-cdn.alpinelinux.org/alpine/latest-stable/releases/x86_64"
    req = urllib.request.Request(ALPINE_X64_LATEST, headers={"User-Agent": "OpenXiRang-Verify/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        txt = resp.read().decode("utf-8")
    m_root = re.search(r"file:\s*(alpine-minirootfs-[^\s]+-x86_64\.tar\.gz)", txt)
    m_iso = re.search(r"file:\s*(alpine-netboot-[^\s]+-x86_64\.tar\.gz)", txt)
    assert m_root and m_iso, f"Failed to parse {ALPINE_X64_LATEST}"
    tar_root = download(f"{base}/{m_root.group(1)}", cache / m_root.group(1))
    tar_net = download(f"{base}/{m_iso.group(1)}", cache / m_iso.group(1))
    with tarfile.open(tar_net, "r:gz") as tf:
        for m in tf.getmembers():
            if m.name.endswith("vmlinuz-virt") or m.name.endswith("vmlinuz-lts"):
                with tf.extractfile(m) as src, open(vmlinuz, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                break
    raw = vmlinuz.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        vmlinuz.write_bytes(gzip.decompress(raw))
    return vmlinuz, tar_root


def bundle_inner_qemu(inner_dir: pathlib.Path, probe_elf: pathlib.Path) -> None:
    qemu_bin = pathlib.Path(shutil.which("qemu-system-riscv64") or "/usr/bin/qemu-system-riscv64")
    assert qemu_bin.exists(), "qemu-system-riscv64 not found"
    (inner_dir / "lib").mkdir(parents=True, exist_ok=True)
    (inner_dir / "share").mkdir(parents=True, exist_ok=True)
    shutil.copy2(qemu_bin, inner_dir / "qemu-system-riscv64")
    shutil.copy2(probe_elf, inner_dir / "sbi_probe.elf")

    opensbi = next((p for p in (
        pathlib.Path("/usr/share/qemu/opensbi-riscv64-generic-fw_dynamic.bin"),
        pathlib.Path("/usr/lib/riscv64-linux-gnu/opensbi/generic/fw_dynamic.bin"),
    ) if p.exists()), None)
    assert opensbi is not None, "OpenSBI fw_dynamic.bin not found"
    shutil.copy2(opensbi, inner_dir / "share/opensbi-riscv64-generic-fw_dynamic.bin")

    ld_out = subprocess.run(["ldd", str(qemu_bin)], capture_output=True, text=True, check=True).stdout
    for line in ld_out.splitlines():
        m = re.search(r"=>\s+(/\S+)", line)
        src = pathlib.Path(m.group(1)) if m else None
        if not src:
            m2 = re.match(r"\s*(/\S+ld-linux[^\s]+)", line)
            if m2:
                src = pathlib.Path(m2.group(1))
        if src and src.exists():
            dst = inner_dir / ("ld-linux-x86-64.so.2" if "ld-linux" in src.name else f"lib/{src.name}")
            if not dst.exists():
                shutil.copy2(src, dst)


def main() -> int:
    vmlinuz, tar_root = ensure_alpine_x64(pathlib.Path("/tmp/os-cache/alpine-x86_64"))
    work = ROOT / "build/nested_vmm"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    probe = ensure_probe(work / "probe")
    rootfs = work / "rootfs"
    rootfs.mkdir()
    with tarfile.open(tar_root, "r:gz") as tf:
        tf.extractall(rootfs, filter="tar")

    bundle_inner_qemu(rootfs / "opt/inner", probe)

    init_script = """#!/bin/busybox sh
set -eu
trap '/bin/busybox poweroff -f' EXIT
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
/bin/busybox mount -t tmpfs tmpfs /tmp

echo "OUTER_OS_BOOTED arch=$(uname -m)"
/opt/inner/ld-linux-x86-64.so.2 --library-path /opt/inner/lib \
  /opt/inner/qemu-system-riscv64 \
  -L /opt/inner/share \
  -M virt -m 64M -nographic \
  -bios /opt/inner/share/opensbi-riscv64-generic-fw_dynamic.bin \
  -kernel /opt/inner/sbi_probe.elf \
  > /tmp/inner.log 2>&1 || true

cat /tmp/inner.log
grep -q "SBI_IMPL=0x00000001" /tmp/inner.log
grep -q "SBI_PROBE_PASS" /tmp/inner.log
echo "NESTED_VMM_OS_ON_OS_PASS"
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

    has_kvm = pathlib.Path("/dev/kvm").exists() and os.access("/dev/kvm", os.R_OK | os.W_OK)
    kvm_args = ["-enable-kvm", "-cpu", "host"] if has_kvm else ["-accel", "tcg", "-cpu", "max"]
    try:
        _, out = run_pty([
            "qemu-system-x86_64", "-M", "q35", *kvm_args, "-smp", "2", "-m", "512M",
            "-nographic", "-kernel", str(vmlinuz), "-initrd", str(initrd),
            "-append", "console=ttyS0 rdinit=/init panic=-1",
        ], timeout=360)
    except Exception:
        out = ""
    if "OUTER_OS_BOOTED" not in out and has_kvm:
        _, out = run_pty([
            "qemu-system-x86_64", "-M", "q35", "-accel", "tcg", "-cpu", "max", "-smp", "2", "-m", "512M",
            "-nographic", "-kernel", str(vmlinuz), "-initrd", str(initrd),
            "-append", "console=ttyS0 rdinit=/init panic=-1",
        ], timeout=360)

    assert "OUTER_OS_BOOTED arch=x86_64" in out
    assert "SBI_PROBE_PASS" in out
    assert "NESTED_VMM_OS_ON_OS_PASS" in out
    print("[nested_vmm] NESTED_VMM_OS_ON_OS_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
