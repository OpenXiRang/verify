#!/usr/bin/env python3
"""Download and boot real openRuyi-Project/openRuyi-zero RISC-V initramfs on QEMU virt."""
import json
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
RELEASES_API = "https://api.github.com/repos/openRuyi-Project/openRuyi-zero/releases"
PINNED_TAG = "v27-LTS-Preview-RC0"
PINNED_BASE_URL = f"https://github.com/openRuyi-Project/openRuyi-zero/releases/download/{PINNED_TAG}/openruyi-base.cpio.gz"
PINNED_KERN_URL = f"https://github.com/openRuyi-Project/openRuyi-zero/releases/download/{PINNED_TAG}/openruyi-linux-lts-core-vmlinuz-6.18.67-2.1_1311.5.or"
ALPINE_RV64_LATEST = "https://dl-cdn.alpinelinux.org/alpine/latest-stable/releases/riscv64/latest-releases.yaml"


def _gh_headers() -> dict[str, str]:
    headers = {"User-Agent": "OpenXiRang-Verify/1.0"}
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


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


def _discover_release_assets() -> tuple[str | None, str | None]:
    try:
        req = urllib.request.Request(RELEASES_API, headers=_gh_headers())
        with urllib.request.urlopen(req, timeout=30) as resp:
            releases = json.loads(resp.read().decode("utf-8"))
        for rel in releases:
            assets = rel.get("assets") or []
            cpio_a = next((a for a in assets if "base.cpio" in a.get("name", "")), None)
            kern_a = next(
                (a for a in assets if "vmlinuz" in a.get("name", "") and "lts" in a.get("name", "")),
                None,
            ) or next(
                (a for a in assets if "vmlinuz" in a.get("name", "")),
                None,
            )
            if cpio_a:
                return (
                    kern_a.get("browser_download_url") if kern_a else None,
                    cpio_a.get("browser_download_url"),
                )
    except Exception as exc:
        print(f"[openruyi] release API discovery failed ({exc}), using pinned release", flush=True)
    return PINNED_KERN_URL, PINNED_BASE_URL


def ensure_openruyi_files(cache: pathlib.Path) -> tuple[pathlib.Path | None, pathlib.Path]:
    ext = cache / "extracted"
    marker = ext / ".done"
    if not marker.exists():
        if ext.exists():
            shutil.rmtree(ext)
        ext.mkdir(parents=True)
        headers = _gh_headers()
        kern_url, cpio_url = _discover_release_assets()
        downloaded = False
        for k_u, c_u in [(kern_url, cpio_url), (PINNED_KERN_URL, PINNED_BASE_URL)]:
            if not c_u:
                continue
            try:
                cpio_name = c_u.rsplit("/", 1)[-1]
                download(c_u, ext / cpio_name, headers=headers)
                if k_u:
                    kern_name = k_u.rsplit("/", 1)[-1]
                    download(k_u, ext / kern_name, headers=headers)
                marker.write_text("ok\n", encoding="utf-8")
                downloaded = True
                break
            except Exception as exc:
                print(f"[openruyi] release download failed ({exc})", flush=True)
                shutil.rmtree(ext, ignore_errors=True)
                ext.mkdir(parents=True)
        if not downloaded:
            if shutil.which("gh"):
                out = subprocess.check_output([
                    "gh", "run", "list",
                    "--repo", "openRuyi-Project/openRuyi-zero",
                    "--status", "success",
                    "--limit", "1",
                    "--json", "databaseId",
                    "-q", ".[0].databaseId",
                ], text=True).strip()
                assert out, "No successful upstream openRuyi-zero build run found"
                subprocess.run([
                    "gh", "run", "download", out,
                    "--repo", "openRuyi-Project/openRuyi-zero",
                    "-n", "output", "-D", str(ext),
                ], check=True)
                marker.write_text("ok\n", encoding="utf-8")
            else:
                raise RuntimeError("Failed to download openRuyi assets from releases or gh")

    files = sorted(p for p in ext.rglob("*") if p.is_file())
    cpio = next((p for p in files if "base.cpio" in p.name), None) or next((p for p in files if "cpio" in p.name), None)
    assert cpio is not None, f"No cpio/initrd in {ext}: {[p.name for p in files]}"
    kern = next((p for p in files if "vmlinuz" in p.name and "lts" in p.name), None) or next(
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
echo "OPENRUYI_ROOT_FILES=$(ls / | tr '\n' ' ')"
cat /etc/os-release 2>/dev/null || true
echo "OPENRUYI_RISCV64_PASS"
/bin/busybox poweroff -f 2>/dev/null || /sbin/poweroff -f 2>/dev/null || true
""",
        encoding="utf-8",
    )
    xr_init.chmod(0o755)
    ov_cpio = subprocess.run(
        ["sh", "-c", "printf 'xr_init\n' | cpio -o -H newc --quiet | gzip -1"],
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
