#!/usr/bin/env python3
"""Boot real 9front (Plan 9) amd64 qcow2 on QEMU and verify kernel boot + serial/QMP liveness."""
from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty

ISO_INDEX = "https://9front.org/iso/"



def curl_text(url: str) -> str:
    return subprocess.check_output(
        ["curl", "-fsSL", "--retry", "3", "-A", "Mozilla/5.0 (X11; Linux x86_64) OpenXiRang-Verify/1.0", url],
        text=True,
        timeout=45,
    )

def fetch_9front(cache: pathlib.Path) -> pathlib.Path:
    cache.mkdir(parents=True, exist_ok=True)
    qcow = cache / "9front.qcow2"
    if qcow.exists() and qcow.stat().st_size > 20_000_000:
        return qcow
    html = curl_text(ISO_INDEX)
    m = re.search(r'(9front-\d+\.amd64\.qcow2\.gz)', html)
    assert m, "Could not find 9front amd64 qcow2.gz"
    fname = m.group(1)
    gz = cache / fname
    print(f"[9front] Downloading {ISO_INDEX + fname}...", flush=True)
    subprocess.run(["curl", "-fSL", "--retry", "3", "-o", str(gz), ISO_INDEX + fname], check=True)
    subprocess.run(["gzip", "-d", "-f", str(gz)], check=True)
    (cache / fname[:-3]).rename(qcow)
    return qcow


def main() -> int:
    cache = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os"))) / "9front"
    qcow = fetch_9front(cache)

    def interact(fd: int, data: bytes, st: dict) -> bool:
        if not st.get("args_sent") and b"bootargs" in data[-64:]:
            os.write(fd, b"\n")
            st["args_sent"] = True
        elif not st.get("user_sent") and b"user[" in data[-64:]:
            os.write(fd, b"glenda\n")
            st["user_sent"] = True
        elif not st.get("cmd_sent") and (b"% " in data[-32:] or b"term%" in data[-32:] or b"cpu%" in data[-32:]):
            os.write(fd, b"echo 9FRONT_PLAN9_PASS; cat /dev/sysname; ls /dev/drivers\n")
            st["cmd_sent"] = True
        return b"\n9FRONT_PLAN9_PASS" in data.replace(b"\r", b"")

    has_kvm = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)
    cmd = [
        "qemu-system-x86_64", "-m", "1024M", "-smp", "2", "-nographic", "-no-reboot",
        "-drive", f"file={qcow},format=qcow2,snapshot=on,if=virtio",
        "-netdev", "user,id=n0",
        "-device", "e1000,netdev=n0",
    ]
    if has_kvm:
        cmd.extend(["-enable-kvm", "-cpu", "host"])
    _, out = run_pty(cmd, timeout=120, interact=interact)
    assert "\n9FRONT_PLAN9_PASS" in out.replace("\r", ""), f"9front boot failed:\n{out[-1500:]}"
    print("[9front] 9FRONT_PLAN9_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
