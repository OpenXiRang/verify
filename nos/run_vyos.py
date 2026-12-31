#!/usr/bin/env python3
"""Boot real VyOS rolling amd64 ISO on QEMU (direct serial ttyS0) and verify Junos-style transactional commit."""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import shutil

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty

API_URL = "https://api.github.com/repos/vyos/vyos-nightly-build/releases/latest"



def curl_text(url: str) -> str:
    return subprocess.check_output(
        ["curl", "-fsSL", "--retry", "3", "-A", "Mozilla/5.0 (X11; Linux x86_64) OpenXiRang-Verify/1.0", url],
        text=True,
        timeout=45,
    )

def fetch_vyos_iso(cache: pathlib.Path) -> pathlib.Path:
    cache.mkdir(parents=True, exist_ok=True)
    iso = cache / "vyos-rolling-amd64.iso"
    if iso.exists() and iso.stat().st_size > 200_000_000:
        return iso
    data = json.loads(curl_text(API_URL))
    url = None
    for a in data.get("assets", []):
        if a["name"].endswith(".iso"):
            url = a["browser_download_url"]
            break
    assert url, "Could not locate VyOS rolling ISO asset"
    print(f"[vyos] Downloading {url}...", flush=True)
    subprocess.run(["curl", "-fSL", "--retry", "3", "-o", str(iso), url], check=True)
    return iso


def main() -> int:
    cache = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os"))) / "vyos"
    iso = fetch_vyos_iso(cache)
    vmlinuz = cache / "vmlinuz"
    initrd = cache / "initrd.img"
    if not (vmlinuz.exists() and initrd.exists()):
        if shutil.which("7z"):
            subprocess.run(["7z", "e", "-y", f"-o{cache}", str(iso), "live/vmlinuz", "live/initrd.img"], check=True)
        else:
            subprocess.run(["bsdtar", "-xf", str(iso), "-C", str(cache), "live/vmlinuz", "live/initrd.img"], check=True)
            (cache / "live/vmlinuz").rename(vmlinuz)
            (cache / "live/initrd.img").rename(initrd)

    def interact(fd: int, data: bytes, st: dict) -> bool:
        if not st.get("login_sent") and b"login:" in data[-64:]:
            os.write(fd, b"vyos\n")
            st["login_sent"] = True
        elif st.get("login_sent") and not st.get("pw_sent") and b"Password:" in data[-64:]:
            os.write(fd, b"vyos\n")
            st["pw_sent"] = True
        elif st.get("pw_sent") and not st.get("cmd_sent") and (b"vyos@" in data[-64:] and b"$" in data[-16:]):
            os.write(fd, (
                b"configure\n"
                b"set system host-name xr-vyos\n"
                b"set interfaces dummy dum0 address 10.200.0.1/32\n"
                b"commit\n"
                b"exit\n"
                b"/bin/ping -c 2 10.200.0.1 && echo VYOS_COMMIT_PING_PASS\n"
            ))
            st["cmd_sent"] = True
        return b"\nVYOS_COMMIT_PING_PASS" in data.replace(b"\r", b"")

    has_kvm = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)
    cmd = [
        "qemu-system-x86_64", "-m", "2048M", "-smp", "2", "-nographic", "-no-reboot",
        "-kernel", str(vmlinuz),
        "-initrd", str(initrd),
        "-cdrom", str(iso),
        "-append", "boot=live components hostname=vyos username=live nopersistence noautologin nonetworking union=overlay console=ttyS0,115200 net.ifnames=0 biosdevname=0",
        "-netdev", "user,id=n0",
        "-device", "virtio-net-pci,netdev=n0",
    ]
    if has_kvm:
        cmd.extend(["-enable-kvm", "-cpu", "host"])
    _, out = run_pty(cmd, timeout=240, interact=interact)
    assert "\nVYOS_COMMIT_PING_PASS" in out.replace("\r", ""), f"VyOS transactional commit test failed:\n{out[-1500:]}"
    print("[vyos] VYOS_COMMIT_PING_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
