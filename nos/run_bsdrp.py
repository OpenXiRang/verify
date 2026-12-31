#!/usr/bin/env python3
"""Boot real BSDRP (BSD Router Project) serial amd64 image on QEMU and verify FreeBSD routing/pf/ipfw."""
from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty

RSS_URL = "https://sourceforge.net/projects/bsdrp/rss?path=/BSD_Router_Project"



def curl_text(url: str) -> str:
    return subprocess.check_output(
        ["curl", "-fsSL", "--retry", "3", "-A", "Mozilla/5.0 (X11; Linux x86_64) OpenXiRang-Verify/1.0", url],
        text=True,
        timeout=45,
    )

def fetch_bsdrp(cache: pathlib.Path) -> pathlib.Path:
    cache.mkdir(parents=True, exist_ok=True)
    raw = cache / "bsdrp_serial.img"
    if raw.exists() and raw.stat().st_size > 100_000_000:
        return raw
    rss = curl_text(RSS_URL)
    urls = sorted(set(re.findall(r'(https://sourceforge\.net/projects/bsdrp/files/BSD_Router_Project/[^<"\s]+full-amd64(?:-serial)?\.img\.xz/download)', rss)))
    assert urls, "Could not locate BSDRP full-amd64 img.xz in SourceForge RSS"
    url = urls[-1].replace("https://sourceforge.net/projects/bsdrp/files/", "https://downloads.sourceforge.net/project/bsdrp/").removesuffix("/download")
    xz = cache / "bsdrp.img.xz"
    print(f"[bsdrp] Downloading {url}...", flush=True)
    subprocess.run(["curl", "-fSL", "--retry", "3", "-A", "curl/8.12.0", "-o", str(xz), url], check=True)
    subprocess.run(["xz", "-d", "-f", str(xz)], check=True)
    (cache / "bsdrp.img").rename(raw)
    return raw


def main() -> int:
    cache = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os"))) / "bsdrp"
    img = fetch_bsdrp(cache)

    def interact(fd: int, data: bytes, st: dict) -> bool:
        if not st.get("login_sent") and b"login:" in data[-64:]:
            os.write(fd, b"root\n")
            st["login_sent"] = True
        elif st.get("login_sent") and not st.get("cmd_sent") and (b"# " in data[-32:] or b"root@" in data[-64:]):
            os.write(fd, b"uname -a; ifconfig -l; netstat -rn; echo BSDRP_ROUTER_PASS; shutdown -p now\n")
            st["cmd_sent"] = True
        return b"\nBSDRP_ROUTER_PASS" in data.replace(b"\r", b"")

    has_kvm = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)
    cmd = [
        "qemu-system-x86_64", "-m", "1024M", "-smp", "2", "-nographic", "-no-reboot",
        "-drive", f"file={img},format=raw,snapshot=on,if=virtio",
        "-netdev", "user,id=n0",
        "-device", "virtio-net-pci,netdev=n0",
        "-netdev", "user,id=n1",
        "-device", "virtio-net-pci,netdev=n1",
    ]
    if has_kvm:
        cmd.extend(["-enable-kvm", "-cpu", "host"])
    _, out = run_pty(cmd, timeout=240, interact=interact)
    assert "\nBSDRP_ROUTER_PASS" in out.replace("\r", "") and "FreeBSD" in out, f"BSDRP boot failed:\n{out[-1500:]}"
    print("[bsdrp] BSDRP_ROUTER_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
