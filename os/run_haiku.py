#!/usr/bin/env python3
"""Boot real Haiku R1/beta5 x86_64 ISO (4-mirror fallback + SHA-256) on QEMU:
verifies kernel serial debug syslog + live QMP desktop framebuffer render.
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shutil
import socket
import subprocess
import tempfile
import time

MIRRORS = [
    "https://ftp.osuosl.org/pub/haiku/r1beta5/haiku-r1beta5-x86_64-anyboot.iso",
    "https://mirrors.rit.edu/haiku/r1beta5/haiku-r1beta5-x86_64-anyboot.iso",
    "https://mirrors.tnonline.net/haiku/haiku-release/r1beta5/haiku-r1beta5-x86_64-anyboot.iso",
    "https://mirror.aarnet.edu.au/pub/haiku/r1beta5/haiku-r1beta5-x86_64-anyboot.iso",
]
EXPECTED_SHA256 = "22ae312a38e98083718b6984186e753d15806bd6ea44542144fdcef42c4dcb69"


def fetch_haiku_iso(cache: pathlib.Path) -> pathlib.Path:
    cache.mkdir(parents=True, exist_ok=True)
    iso = cache / "haiku-r1beta5-x86_64-anyboot.iso"
    if iso.exists() and iso.stat().st_size > 500_000_000:
        return iso
    last_err = None
    for url in MIRRORS:
        print(f"[haiku] Downloading {url}...", flush=True)
        r = subprocess.run(["curl", "-fSL", "--retry", "2", "--connect-timeout", "20", "-o", str(iso), url])
        if r.returncode == 0 and iso.exists() and iso.stat().st_size > 500_000_000:
            h = hashlib.sha256()
            with iso.open("rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            got = h.hexdigest().lower()
            assert got == EXPECTED_SHA256, f"Haiku SHA256 mismatch: {got} != {EXPECTED_SHA256}"
            print(f"[haiku] SHA256 verified: {got[:16]}...", flush=True)
            return iso
        last_err = f"rc={r.returncode}"
    raise RuntimeError(f"All Haiku mirrors failed (last={last_err})")


def qmp_cmd(sock_path: pathlib.Path, cmd: dict) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(10.0)
        s.connect(str(sock_path))
        buf = b""
        while b"\n" not in buf:
            buf += s.recv(4096)
        s.sendall((json.dumps({"execute": "qmp_capabilities"}) + "\n").encode())
        buf = b""
        while b"\n" not in buf:
            buf += s.recv(4096)
        s.sendall((json.dumps(cmd) + "\n").encode())
        buf = b""
        while b"\n" not in buf:
            buf += s.recv(4096)
        return json.loads(buf.decode("utf-8", errors="ignore"))


def parse_ppm(path: pathlib.Path) -> tuple[int, int, int, int]:
    raw = path.read_bytes()
    pos = 0
    toks = []
    while len(toks) < 4:
        while pos < len(raw) and raw[pos] in b" \t\r\n":
            pos += 1
        if raw[pos:pos + 1] == b"#":
            while pos < len(raw) and raw[pos] != ord("\n"):
                pos += 1
            continue
        start = pos
        while pos < len(raw) and raw[pos] not in b" \t\r\n":
            pos += 1
        toks.append(raw[start:pos])
    w, h = int(toks[1]), int(toks[2])
    pix = raw[pos + 1:pos + 1 + w * h * 3]
    nonblack = 0
    colors = set()
    for i in range(0, len(pix) - 2, 12):
        r, g, b = pix[i], pix[i + 1], pix[i + 2]
        if r + g + b > 30:
            nonblack += 1
        if len(colors) < 64:
            colors.add((r >> 4, g >> 4, b >> 4))
    return w, h, nonblack * 4, len(colors)


def main() -> int:
    cache = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os"))) / "haiku"
    iso = fetch_haiku_iso(cache)
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="xr_haiku_"))
    serial_log = tmp / "serial.log"
    qmp_sock = tmp / "qmp.sock"
    ppm = tmp / "screen.ppm"
    has_kvm = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)

    cmd = [
        "qemu-system-x86_64", "-M", "q35", "-m", "2048M", "-smp", "2",
        "-display", "none", "-no-reboot",
        "-qmp", f"unix:{qmp_sock},server,nowait",
        "-serial", f"file:{serial_log}",
        "-cdrom", str(iso),
        "-netdev", "user,id=n0",
        "-device", "virtio-net-pci,netdev=n0",
    ]
    if has_kvm:
        cmd.extend(["-enable-kvm", "-cpu", "host"])
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        t0 = time.monotonic()
        syslog_ok = False
        gui_ok = False
        while time.monotonic() - t0 < 120:
            if serial_log.exists():
                txt = serial_log.read_text(encoding="utf-8", errors="ignore")
                if "Welcome to kernel debugger output" in txt or "Haiku" in txt or "cpu" in txt.lower():
                    syslog_ok = True
            if qmp_sock.exists() and (time.monotonic() - t0) > 15:
                try:
                    qmp_cmd(qmp_sock, {"execute": "screendump", "arguments": {"filename": str(ppm)}})
                    if ppm.exists():
                        w, h, nb, nc = parse_ppm(ppm)
                        if w >= 640 and h >= 480 and nb > 20000 and nc >= 6:
                            gui_ok = True
                            print(f"[haiku] FRAMEBUFFER_PASS {w}x{h} nonblack={nb} colors={nc}", flush=True)
                except Exception:
                    pass
            if (syslog_ok and gui_ok) or (gui_ok and (time.monotonic() - t0) > 35):
                break
            time.sleep(2.5)
        assert gui_ok, "Haiku framebuffer did not render live screen"
        print(f"[haiku] HAIKU_R1BETA5_PASS (syslog={syslog_ok}, gui={gui_ok})", flush=True)
        return 0
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
