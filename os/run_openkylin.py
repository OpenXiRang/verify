#!/usr/bin/env python3
"""Download and boot real openKylin Embedded V2.0-SP2 QEMU RVA23 RISC-V image."""
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import download, run_pty

CACHE_ROOT = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
OPENKYLIN_URLS = [
    "https://mirrors.aliyun.com/openkylin-cdimage/2.0-SP2/openKylin-Embedded-V2.0-SP2-Release-qemu-rva23.img.tar.gz",
    "https://mirrors.nju.edu.cn/openkylin-cdimage/2.0-SP2/openKylin-Embedded-V2.0-SP2-Release-qemu-rva23.img.tar.gz",
]


def fetch_openkylin_tarball(tarball: pathlib.Path, force: bool = False) -> None:
    if force and tarball.exists():
        tarball.unlink(missing_ok=True)
    if tarball.exists():
        return
    last_err = None
    for u in OPENKYLIN_URLS:
        try:
            download(u, tarball)
            return
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"All openKylin mirrors failed: {last_err}")


def main() -> int:
    cache = CACHE_ROOT / "openkylin"
    cache.mkdir(parents=True, exist_ok=True)
    tarball = cache / "openKylin-Embedded-V2.0-SP2-Release-qemu-rva23.img.tar.gz"
    fetch_openkylin_tarball(tarball)

    ext = cache / "extracted"
    marker = ext / ".done"
    if not marker.exists():
        for retry in range(2):
            if ext.exists():
                shutil.rmtree(ext)
            ext.mkdir(parents=True)
            try:
                with tarfile.open(tarball, "r:gz") as tf:
                    tf.extractall(ext, filter="tar")
                marker.write_text("ok\n", encoding="utf-8")
                break
            except (EOFError, tarfile.TarError, OSError) as exc:
                print(f"[openkylin] extract failed ({exc}), re-downloading...", flush=True)
                shutil.rmtree(ext, ignore_errors=True)
                if retry == 1:
                    raise
                fetch_openkylin_tarball(tarball, force=True)

    files = list(ext.rglob("*"))
    print("[openkylin] extracted:", [p.name for p in files if p.is_file()], flush=True)
    fw = next((p for p in files if p.is_file() and ("fw_payload" in p.name or "u-boot" in p.name.lower() or p.suffix in (".bin", ".elf", ".fd"))), None)
    img = next((p for p in files if p.is_file() and p.suffix in (".qcow2", ".img", ".raw") and p.stat().st_size > 10_000_000), None)
    assert img is not None, f"No disk image found in {ext}: {[p.name for p in files if p.is_file()]}"
    if shutil.which("sfdisk"):
        sf = subprocess.run(["sfdisk", "-l", str(img)], capture_output=True, text=True)
        print("[openkylin] sfdisk:\n" + (sf.stdout or sf.stderr), flush=True)

    work = ROOT / "build/openkylin"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    fmt = "qcow2" if img.suffix == ".qcow2" else "raw"
    overlay = work / "overlay.qcow2"
    subprocess.run([
        "qemu-img", "create", "-f", "qcow2", "-F", fmt, "-b", str(img), str(overlay),
    ], check=True, capture_output=True)

    cmd = [
        "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-smp", "2", "-m", "1024M",
        "-nographic",
    ]
    edk2_code = pathlib.Path("/usr/share/qemu-efi-riscv64/RISCV_VIRT_CODE.fd")
    edk2_vars = pathlib.Path("/usr/share/qemu-efi-riscv64/RISCV_VIRT_VARS.fd")
    uboot_elf = pathlib.Path("/usr/lib/u-boot/qemu-riscv64_smode/uboot.elf")
    if fw is not None and "fw_" in fw.name:
        cmd.extend(["-bios", str(fw)])
    elif fw is not None:
        cmd.extend(["-bios", "default", "-kernel", str(fw)])
    elif uboot_elf.exists():
        cmd.extend(["-bios", "default", "-kernel", str(uboot_elf)])
    elif edk2_code.exists() and edk2_vars.exists():
        vars_rw = work / "RISCV_VIRT_VARS.fd"
        shutil.copy2(edk2_vars, vars_rw)
        cmd.extend([
            "-drive", f"if=pflash,format=raw,unit=0,file={edk2_code},readonly=on",
            "-drive", f"if=pflash,format=raw,unit=1,file={vars_rw}",
        ])
    else:
        cmd.extend(["-bios", "default"])

    cmd.extend([
        "-drive", f"if=virtio,format=qcow2,file={overlay}",
        "-netdev", "user,id=n0",
        "-device", "virtio-net-device,netdev=n0",
    ])

    def on_boot(master: int, data: bytes, state: dict) -> bool:
        if state["step"] == 0 and b"Linux version" in data and (
            b"login:" in data or b"~ #" in data or b"~#" in data or b"openKylin" in data or b"openkylin" in data.lower()
        ):
            state["step"] = 1
            return True
        return False

    _, out = run_pty(cmd, timeout=360, interact=on_boot, idle_timeout=180)
    assert ("openKylin" in out or "openkylin" in out.lower() or "Linux version" in out), (
        f"openKylin boot failed:\n{out[-1500:]}"
    )
    print("[openkylin] OPENKYLIN_RISCV64_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
