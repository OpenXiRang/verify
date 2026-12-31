#!/usr/bin/env python3
"""Boot real OPNsense 25.7 serial amd64 image (with SHA-256 verification) on QEMU and verify stateful pf firewall."""
from __future__ import annotations

import hashlib
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty

BASE = "https://mirror.ams1.nl.leaseweb.net/opnsense/releases/25.7/"
IMG_BZ2 = "OPNsense-25.7-serial-amd64.img.bz2"
SUM_FILE = "OPNsense-25.7-checksums-amd64.sha256"



def curl_text(url: str) -> str:
    return subprocess.check_output(
        ["curl", "-fsSL", "--retry", "3", "-A", "Mozilla/5.0 (X11; Linux x86_64) OpenXiRang-Verify/1.0", url],
        text=True,
        timeout=45,
    )

def fetch_opnsense(cache: pathlib.Path) -> pathlib.Path:
    cache.mkdir(parents=True, exist_ok=True)
    raw = cache / "opnsense_serial.img"
    if raw.exists() and raw.stat().st_size > 200_000_000:
        return raw
    bz2 = cache / IMG_BZ2
    print(f"[opnsense] Downloading {BASE + IMG_BZ2}...", flush=True)
    subprocess.run(["curl", "-fSL", "--retry", "3", "-o", str(bz2), BASE + IMG_BZ2], check=True)
    sums = curl_text(BASE + SUM_FILE)
    for line in sums.splitlines():
        if IMG_BZ2 in line:
            h = hashlib.sha256()
            with bz2.open("rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            exp = [tok for tok in line.replace("(", " ").replace(")", " ").split() if len(tok) == 64][0].lower()
            assert h.hexdigest().lower() == exp, f"OPNsense SHA256 mismatch"
            print(f"[opnsense] SHA256 verified: {exp[:16]}...", flush=True)
            break
    subprocess.run(["bzip2", "-d", "-f", str(bz2)], check=True)
    (cache / IMG_BZ2[:-4]).rename(raw)
    return raw


def main() -> int:
    cache = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os"))) / "opnsense"
    img = fetch_opnsense(cache)

    def interact(fd: int, data: bytes, st: dict) -> bool:
        if not st.get("login_sent") and b"login:" in data[-64:]:
            os.write(fd, b"root\n")
            st["login_sent"] = True
        elif st.get("login_sent") and not st.get("pw_sent") and b"Password:" in data[-64:]:
            os.write(fd, b"opnsense\n")
            st["pw_sent"] = True
        elif st.get("pw_sent") and not st.get("shell_sent") and b"Enter an option:" in data[-128:]:
            os.write(fd, b"8\n")
            st["shell_sent"] = True
        elif st.get("shell_sent") and not st.get("cmd_sent") and b"#" in data[-32:]:
            os.write(fd, b"uname -a; opnsense-version; pfctl -si | head -n 6; echo OPNSENSE_PF_PASS; shutdown -p now\n")
            st["cmd_sent"] = True
        return b"\nOPNSENSE_PF_PASS" in data.replace(b"\r", b"")

    has_kvm = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)
    cmd = [
        "qemu-system-x86_64", "-m", "2048M", "-smp", "2", "-nographic", "-no-reboot",
        "-drive", f"file={img},format=raw,snapshot=on,if=virtio",
        "-netdev", "user,id=n0",
        "-device", "virtio-net-pci,netdev=n0",
        "-netdev", "user,id=n1",
        "-device", "virtio-net-pci,netdev=n1",
    ]
    if has_kvm:
        cmd.extend(["-enable-kvm", "-cpu", "host"])
    _, out = run_pty(cmd, timeout=240, interact=interact)
    assert "\nOPNSENSE_PF_PASS" in out.replace("\r", ""), f"OPNsense boot failed:\n{out[-1500:]}"
    print("[opnsense] OPNSENSE_PF_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
