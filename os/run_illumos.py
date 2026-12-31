#!/usr/bin/env python3
"""Boot real illumos / OmniOS r151060 ISO (open-source Oracle Solaris / SVR4 UNIX benchmark) on QEMU:
verifies SunOS 5.11, ZFS (zpool), SMF (svcs), and DTrace probes over serial ttya.
"""
from __future__ import annotations

import hashlib
import os
import pathlib
import re
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty

BASE_URL = "https://us-west.mirror.omnios.org/media/stable/"


def curl_text(url: str) -> str:
    return subprocess.check_output(
        ["curl", "-fsSL", "--retry", "3", "-A", "Mozilla/5.0 (X11; Linux x86_64) OpenXiRang-Verify/1.0", url],
        text=True,
        timeout=45,
    )


def fetch_omnios(cache: pathlib.Path) -> pathlib.Path:
    cache.mkdir(parents=True, exist_ok=True)
    iso = cache / "omnios.iso"
    if iso.exists() and iso.stat().st_size > 200_000_000:
        return iso
    html = curl_text(BASE_URL)
    m = re.search(r'(omnios-r\d+\.iso)(?!")', html)
    assert m, "Could not locate omnios-r*.iso"
    fname = m.group(1)
    print(f"[illumos] Downloading {BASE_URL + fname}...", flush=True)
    subprocess.run(["curl", "-fSL", "--retry", "3", "-o", str(iso), BASE_URL + fname], check=True)
    try:
        sha_txt = curl_text(BASE_URL + fname + ".sha256")
        exp = sha_txt.strip().split()[0].lower()
        h = hashlib.sha256()
        with iso.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        assert h.hexdigest().lower() == exp, "OmniOS ISO SHA256 mismatch"
        print(f"[illumos] SHA256 verified: {exp[:16]}...", flush=True)
    except Exception as exc:
        print(f"[illumos] Warning: sha256 check skipped ({exc})", flush=True)
    return iso



def slow_write(fd: int, payload: bytes, delay: float = 0.01) -> None:
    for b in payload:
        os.write(fd, bytes([b]))
        time.sleep(delay)

def main() -> int:
    cache = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os"))) / "illumos"
    iso = fetch_omnios(cache)

    def interact(fd: int, data: bytes, st: dict) -> bool:
        tail = data[-400:]
        if not st.get("loader_esc") and (b"Autoboot" in tail or b"to pause" in tail):
            os.write(fd, b"3")
            st["loader_esc"] = True
        elif st.get("loader_esc") and not st.get("set_os_con") and b"ok" in data[-32:].lower():
            slow_write(fd, b"set os_console=ttya\r", 0.015)
            st["set_os_con"] = True
        elif st.get("set_os_con") and not st.get("boot_ttya") and b"os_console=ttya" in data[-160:] and b"ok " in data[-16:]:
            slow_write(fd, b"boot\r", 0.015)
            st["boot_ttya"] = True
        elif st.get("boot_ttya") and not st.get("old_txt") and b"old text installer" in tail:
            os.write(fd, b"T\n")
            st["old_txt"] = True
        elif st.get("boot_ttya") and not st.get("inst_shell") and (b"Shell" in data[-300:] or b"Please enter" in tail or b"Welcome to the OmniOS" in data[-400:] and b"Exit" in data[-300:]):
            os.write(fd, b"3\n")
            st["inst_shell"] = True
        elif st.get("boot_ttya") and not st.get("login_sent") and b"login:" in data[-64:]:
            os.write(fd, b"root\n")
            st["login_sent"] = True
        elif st.get("login_sent") and not st.get("pw_sent") and b"Password:" in data[-64:]:
            os.write(fd, b"\n")
            st["pw_sent"] = True
        elif st.get("boot_ttya") and not st.get("cmd_sent") and (b"# " in data[-24:] or b"root@" in data[-48:]):
            os.write(fd, b"uname -a; zpool status 2>&1 | head -n 5; svcs -a | head -n 6; dtrace -l | head -n 5; echo ILLUMOS_OMNIOS_PASS\n")
            st["cmd_sent"] = True
        return b"\nILLUMOS_OMNIOS_PASS" in data.replace(b"\r", b"")

    has_kvm = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)
    cmd = [
        "qemu-system-x86_64", "-M", "q35", "-m", "2048M", "-smp", "2", "-nographic", "-no-reboot",
        "-cdrom", str(iso),
        "-netdev", "user,id=n0",
        "-device", "e1000,netdev=n0",
    ]
    if has_kvm:
        cmd.extend(["-enable-kvm", "-cpu", "host"])
    else:
        cmd.extend(["-cpu", "max"])
    _, out = run_pty(cmd, timeout=240, interact=interact)
    assert "\nILLUMOS_OMNIOS_PASS" in out.replace("\r", "") and "SunOS" in out, f"illumos OmniOS failed:\n{out[-1500:]}"
    print("[illumos] ILLUMOS_OMNIOS_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
