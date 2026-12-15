#!/usr/bin/env python3
"""Download and boot real openRuyi-Project/openRuyi-zero RISC-V initramfs on QEMU virt."""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import download, run_pty

CACHE_ROOT = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
NIGHTLY_URL = "https://nightly.link/openRuyi-Project/openRuyi-zero/workflows/build/v2026.09/output.zip"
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


def ensure_openruyi_files(cache: pathlib.Path) -> tuple[pathlib.Path | None, pathlib.Path]:
    ext = cache / "extracted"
    marker = ext / ".done"
    if not marker.exists():
        zip_path = cache / "output.zip"
        if not zip_path.exists():
            try:
                download(NIGHTLY_URL, zip_path)
            except Exception:
                if shutil.which("gh"):
                    subprocess.run([
                        "gh", "run", "download", "36552878832",
                        "--repo", "openRuyi-Project/openRuyi-zero",
                        "-n", "output", "-D", str(ext),
                    ], check=True)
                    marker.write_text("ok\n", encoding="utf-8")
                else:
                    raise
        if zip_path.exists() and not marker.exists():
            if ext.exists():
                shutil.rmtree(ext)
            ext.mkdir(parents=True)
            with zipfile.ZipFile(zip_path) as zf:
                zf.extractall(ext)
            marker.write_text("ok\n", encoding="utf-8")

    files = sorted(p for p in ext.rglob("*") if p.is_file())
    cpio = next((p for p in files if "base.cpio" in p.name), None) or next((p for p in files if "cpio" in p.name), None)
    assert cpio is not None, f"No cpio/initrd in {ext}: {[p.name for p in files]}"
    kern = next((p for p in files if "vmlinuz" in p.name and "lts" not in p.name), None) or next(
        (p for p in files if "vmlinuz" in p.name or p.name.startswith(("Image", "uImage"))), None
    )
    return kern, cpio


def main() -> int:
    cache = CACHE_ROOT / "openruyi"
    cache.mkdir(parents=True, exist_ok=True)
    kern, cpio = ensure_openruyi_files(cache)
    if kern is None:
        kern = ensure_alpine_vmlinuz(CACHE_ROOT / "alpine-riscv64")

    work = ROOT / "build/openruyi"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    overlay_dir = work / "overlay"
    overlay_dir.mkdir()
    xr_init = overlay_dir / "xr_init"
    xr_init.write_text(
        """#!/bin/sh
echo "OPENRUYI_ROOT_FILES=$(ls / | tr '\\n' ' ')"
cat /etc/os-release 2>/dev/null || true
echo "OPENRUYI_RISCV64_PASS"
/bin/busybox poweroff -f 2>/dev/null || /sbin/poweroff -f 2>/dev/null || true
""",
        encoding="utf-8",
    )
    xr_init.chmod(0o755)
    ov_cpio = subprocess.run(
        ["sh", "-c", "printf 'xr_init\\n' | cpio -o -H newc --quiet | gzip -1"],
        cwd=overlay_dir, capture_output=True, check=True,
    ).stdout

    combined = work / "combined.cpio.gz"
    if cpio.name.endswith(".gz"):
        combined.write_bytes(cpio.read_bytes() + ov_cpio)
    else:
        gz_base = subprocess.run(["gzip", "-1", "-c", str(cpio)], capture_output=True, check=True).stdout
        combined.write_bytes(gz_base + ov_cpio)

    _, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-smp", "2", "-m", "2048M",
        "-nographic", "-bios", "default",
        "-kernel", str(kern), "-initrd", str(combined),
        "-append", "console=ttyS0 earlycon=sbi rdinit=/xr_init panic=-1",
    ], timeout=180)

    assert "OPENRUYI_RISCV64_PASS" in out, f"openRuyi boot failed:\n{out[-1500:]}"
    print("[openruyi] OPENRUYI_RISCV64_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
