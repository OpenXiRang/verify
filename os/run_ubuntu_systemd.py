#!/usr/bin/env python3
"""Boot real Ubuntu 26.04 (Resolute) riscv64 cloud image with systemd PID 1 + NoCloud seed on QEMU virt."""
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import download, run_pty

CACHE_ROOT = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
UBUNTU_IMG_URL = "https://cloud-images.ubuntu.com/releases/26.04/release/ubuntu-26.04-server-cloudimg-riscv64.img"


def find_edk2_riscv() -> tuple[pathlib.Path, pathlib.Path]:
    code_candidates = [
        pathlib.Path("/usr/share/qemu-efi-riscv64/RISCV_VIRT_CODE.fd"),
        pathlib.Path("/usr/share/AAVMF/RISCV_VIRT_CODE.fd"),
        pathlib.Path("/usr/share/edk2/riscv/RISCV_VIRT_CODE.fd"),
    ]
    vars_candidates = [
        pathlib.Path("/usr/share/qemu-efi-riscv64/RISCV_VIRT_VARS.fd"),
        pathlib.Path("/usr/share/AAVMF/RISCV_VIRT_VARS.fd"),
        pathlib.Path("/usr/share/edk2/riscv/RISCV_VIRT_VARS.fd"),
    ]
    code = next((p for p in code_candidates if p.exists()), None)
    vars_f = next((p for p in vars_candidates if p.exists()), None)
    if not code or not vars_f:
        raise FileNotFoundError("Missing RISCV_VIRT_CODE.fd / RISCV_VIRT_VARS.fd (install qemu-efi-riscv64)")
    return code, vars_f


def build_nocloud_seed(work: pathlib.Path) -> pathlib.Path:
    seed_img = work / "seed.img"
    meta = work / "meta-data"
    user = work / "user-data"
    meta.write_text("instance-id: xirang-ubuntu2604\nlocal-hostname: xirang-ubuntu\n", encoding="utf-8")
    user.write_text(
        """#cloud-config
bootcmd:
  - systemctl mask systemd-networkd-wait-online.service
runcmd:
  - |
    set -eu
    exec > /dev/ttyS0 2>&1
    PID1=$(readlink -f /proc/1/exe || true)
    echo "UBUNTU_PID1=$PID1"
    echo "$PID1" | grep -q systemd
    systemctl is-system-running || true
    systemctl list-units --type=service --state=running --no-pager | head -n 5
    systemd-run --wait --pipe /bin/echo SYSTEMD_TRANSIENT_UNIT_OK
    echo "UBUNTU_2604_SYSTEMD_PASS"
    sync
    poweroff -f
""",
        encoding="utf-8",
    )
    subprocess.run(["dd", "if=/dev/zero", f"of={seed_img}", "bs=1M", "count=2"], check=True, capture_output=True)
    subprocess.run(["mkfs.vfat", "-n", "CIDATA", str(seed_img)], check=True, capture_output=True)
    subprocess.run(["mcopy", "-i", str(seed_img), str(meta), "::meta-data"], check=True)
    subprocess.run(["mcopy", "-i", str(seed_img), str(user), "::user-data"], check=True)
    return seed_img


def main() -> int:
    cache = CACHE_ROOT / "ubuntu-26.04"
    cache.mkdir(parents=True, exist_ok=True)
    base_img = cache / "ubuntu-26.04-server-cloudimg-riscv64.img"
    if not base_img.exists():
        download(UBUNTU_IMG_URL, base_img)

    work = ROOT / "build/ubuntu_systemd"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    overlay = work / "overlay.qcow2"
    subprocess.run([
        "qemu-img", "create", "-f", "qcow2", "-F", "qcow2",
        "-b", str(base_img), str(overlay),
    ], check=True, capture_output=True)

    seed_img = build_nocloud_seed(work)
    code_fd, vars_src = find_edk2_riscv()
    vars_rw = work / "RISCV_VIRT_VARS.fd"
    shutil.copy2(vars_src, vars_rw)

    _, out = run_pty([
        "qemu-system-riscv64",
        "-M", "virt", "-cpu", "rva23s64", "-smp", "2", "-m", "1536M",
        "-nographic",
        "-drive", f"if=pflash,format=raw,unit=0,file={code_fd},readonly=on",
        "-drive", f"if=pflash,format=raw,unit=1,file={vars_rw}",
        "-drive", f"if=virtio,format=qcow2,file={overlay}",
        "-drive", f"if=virtio,format=raw,file={seed_img}",
        "-netdev", "user,id=n0",
        "-device", "virtio-net-device,netdev=n0",
    ], timeout=360)

    assert "UBUNTU_PID1=/usr/lib/systemd/systemd" in out, f"systemd PID 1 missing:\n{out[-1500:]}"
    assert "Finished with result: success" in out, f"systemd-run failed:\n{out[-1500:]}"
    assert "UBUNTU_2604_SYSTEMD_PASS" in out, f"Ubuntu 26.04 systemd failed:\n{out[-1500:]}"
    print("[ubuntu_systemd] UBUNTU_2604_SYSTEMD_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
