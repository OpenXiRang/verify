#!/usr/bin/env python3
"""Boot real Redox OS x86_64 server image (with SHA-256 verification) under OVMF UEFI on QEMU q35."""
from __future__ import annotations

import hashlib
import os
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty

BASE_URL = "https://static.redox-os.org/img/x86_64/"



def curl_text(url: str) -> str:
    return subprocess.check_output(
        ["curl", "-fsSL", "--retry", "3", "-A", "Mozilla/5.0 (X11; Linux x86_64) OpenXiRang-Verify/1.0", url],
        text=True,
        timeout=45,
    )

def fetch_redox_image(cache: pathlib.Path) -> pathlib.Path:
    cache.mkdir(parents=True, exist_ok=True)
    raw = cache / "redox_server.img"
    if raw.exists() and raw.stat().st_size > 10_000_000:
        return raw
    idx = curl_text(BASE_URL)
    m = re.search(r'(redox_server_x86_64_[^"\']+_harddrive\.img\.zst)', idx)
    assert m, "Could not locate redox_server_x86_64 harddrive.img.zst"
    fname = m.group(1)
    zst = cache / fname
    print(f"[redox] Downloading {BASE_URL + fname}...", flush=True)
    subprocess.run(["curl", "-fSL", "--retry", "3", "--retry-all-errors", "-A", "Mozilla/5.0 (X11; Linux x86_64) OpenXiRang-Verify/1.0", "-o", str(zst), BASE_URL + fname], check=True)
    sums = curl_text(BASE_URL + "SHA256SUM")
    for line in sums.splitlines():
        if fname in line:
            exp = line.split()[0].strip().lower()
            got = hashlib.sha256(zst.read_bytes()).hexdigest().lower()
            assert got == exp, f"Redox SHA256 mismatch: {got} != {exp}"
            print(f"[redox] SHA256 verified: {got[:16]}...", flush=True)
            break
    subprocess.run(["zstd", "-d", "--sparse", "-f", str(zst), "-o", str(raw)], check=True)
    zst.unlink(missing_ok=True)
    return raw


def main() -> int:
    cache = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os"))) / "redox"
    img = fetch_redox_image(cache)
    ovmf_code = pathlib.Path("/usr/share/OVMF/OVMF_CODE_4M.fd")
    ovmf_vars = pathlib.Path("/usr/share/OVMF/OVMF_VARS_4M.fd")
    assert ovmf_code.exists() and ovmf_vars.exists(), "OVMF firmware missing"
    vars_copy = cache / "OVMF_VARS_redox.fd"
    shutil.copy2(ovmf_vars, vars_copy)

    def interact(fd: int, data: bytes, st: dict) -> bool:
        if not st.get("boot_enter") and b"select mode" in data:
            os.write(fd, b"\r")
            st["boot_enter"] = True
        elif st.get("boot_enter") and not st.get("login_sent") and b"login:" in data[-80:].lower():
            os.write(fd, b"root\r")
            st["login_sent"] = True
        elif st.get("login_sent") and not st.get("pw_sent") and b"password:" in data[-64:].lower():
            os.write(fd, b"password\r")
            st["pw_sent"] = True
        elif st.get("pw_sent") and not st.get("cmd_sent") and (b"# " in data[-32:] or b"root@" in data[-64:] or b"$ " in data[-32:] or b"]#" in data[-32:] or b"~" in data[-16:]):
            os.write(fd, b"uname -a; ls /scheme; echo REDOX_OS_SCHEMES_PASS\r")
            st["cmd_sent"] = True
        return b"\nREDOX_OS_SCHEMES_PASS" in data.replace(b"\r", b"")

    has_kvm = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)
    cmd = [
        "qemu-system-x86_64", "-M", "q35", "-m", "1024M", "-smp", "2", "-nographic", "-no-reboot",
        "-drive", f"if=pflash,format=raw,readonly=on,file={ovmf_code}",
        "-drive", f"if=pflash,format=raw,file={vars_copy}",
        "-drive", f"file={img},format=raw,snapshot=on,if=none,id=hd0",
        "-device", "ich9-ahci,id=ahci",
        "-device", "ide-hd,drive=hd0,bus=ahci.0",
        "-netdev", "user,id=n0",
        "-device", "e1000,netdev=n0",
    ]
    if has_kvm:
        cmd.extend(["-enable-kvm", "-cpu", "host"])
    else:
        cmd.extend(["-cpu", "max"])

    _, out = run_pty(cmd, timeout=180, interact=interact)
    assert "\nREDOX_OS_SCHEMES_PASS" in out.replace("\r", ""), f"Redox boot failed:\n{out[-1500:]}"
    print("[redox] REDOX_OS_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
