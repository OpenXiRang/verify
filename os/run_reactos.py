#!/usr/bin/env python3
"""Verify ReactOS 0.4.15 LiveCD (NT kernel/WDM/Win32k GUI) on QEMU x86 KVM/TCG."""
import json
import os
import pathlib
import pty
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import time

CACHE_ROOT = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
REACTOS_URL = "https://github.com/reactos/reactos/releases/download/0.4.15-release/ReactOS-0.4.15-release-1-gdbb43bbaeb2-x86-live.zip"


def free_vnc_display() -> int:
    for disp in range(20, 70):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", 5900 + disp)) != 0:
                return disp
    return 33


def ensure_reactos_iso() -> pathlib.Path:
    cache = CACHE_ROOT / "reactos-0.4.15"
    ready = cache / ".ready"
    if ready.exists():
        isos = list(cache.glob("*.iso"))
        if isos:
            return isos[0]
    if cache.exists():
        shutil.rmtree(cache)
    cache.mkdir(parents=True, exist_ok=True)
    zip_path = cache / "reactos-live.zip"
    print(f"[reactos_nt] Downloading ReactOS 0.4.15 LiveCD from {REACTOS_URL}...", flush=True)
    subprocess.run(["curl", "-fSL", "--retry", "3", "--connect-timeout", "20", "-o", str(zip_path), REACTOS_URL], check=True)
    subprocess.run(["unzip", "-q", "-o", str(zip_path), "-d", str(cache)], check=True)
    zip_path.unlink(missing_ok=True)
    isos = list(cache.rglob("*.iso"))
    assert isos, f"No .iso found in {cache}"
    ready.write_text("reactos-0.4.15\n", encoding="utf-8")
    return isos[0]


def parse_ppm_p6(path: pathlib.Path) -> tuple[int, int, int, int]:
    raw = path.read_bytes()
    pos = 0
    tokens: list[bytes] = []
    while len(tokens) < 4:
        while pos < len(raw) and raw[pos] in b" \t\r\n":
            pos += 1
        if raw[pos : pos + 1] == b"#":
            while pos < len(raw) and raw[pos] != ord("\n"):
                pos += 1
            continue
        start = pos
        while pos < len(raw) and raw[pos] not in b" \t\r\n":
            pos += 1
        tokens.append(raw[start:pos])
    magic, w_b, h_b, maxval_b = tokens
    assert magic == b"P6" and int(maxval_b) == 255, f"Unexpected PPM header: {tokens}"
    w, h = int(w_b), int(h_b)
    pos += 1
    pix = raw[pos : pos + w * h * 3]
    nonblack = 0
    colors: set[tuple[int, int, int]] = set()
    for idx in range(0, len(pix) - 2, 12):
        r, g, b = pix[idx], pix[idx + 1], pix[idx + 2]
        if r + g + b > 30:
            nonblack += 1
        if len(colors) < 64:
            colors.add((r >> 4, g >> 4, b >> 4))
    return w, h, nonblack * 4, len(colors)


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
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            buf += chunk
            for line in buf.splitlines():
                obj = json.loads(line.decode("utf-8", errors="replace"))
                if "return" in obj or "error" in obj:
                    return obj
    return {}


def main() -> int:
    iso = ensure_reactos_iso()
    has_kvm = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)
    qemu_bin = shutil.which("qemu-system-i386") or shutil.which("qemu-system-x86_64")
    assert qemu_bin, "qemu-system-i386 or qemu-system-x86_64 required"

    vnc_disp = free_vnc_display()
    tmpdir = pathlib.Path(tempfile.mkdtemp(prefix="xr_reactos_"))
    qmp_sock = tmpdir / "qmp.sock"
    ppm_path = tmpdir / "screen.ppm"

    cmd = [
        qemu_bin,
        "-M", "pc",
        "-m", "1024M",
        "-smp", "2",
        "-cdrom", str(iso),
        "-boot", "d",
        "-vga", "std",
        "-display", "none",
        "-vnc", f"127.0.0.1:{vnc_disp}",
        "-qmp", f"unix:{qmp_sock},server=on,wait=off",
        "-serial", "stdio",
    ]
    if has_kvm:
        cmd.extend(["-enable-kvm", "-cpu", "host"])
    else:
        cmd.extend(["-accel", "tcg,thread=multi"])

    print(f"[reactos_nt] Booting {iso.name} (kvm={has_kvm}, vnc=:{vnc_disp})...", flush=True)
    master, slave = pty.openpty()
    proc = subprocess.Popen(cmd, stdin=slave, stdout=slave, stderr=slave, close_fds=True, start_new_session=True)
    os.close(slave)

    buf = bytearray()
    t0 = time.monotonic()
    sent_boot_key = False
    gui_ok = False
    timeout = 120.0 if has_kvm else 240.0

    try:
        while time.monotonic() - t0 < timeout:
            while select.select([master], [], [], 0.05)[0]:
                try:
                    data = os.read(master, 65536)
                    if not data:
                        break
                    buf.extend(data)
                except OSError:
                    break

            elapsed = time.monotonic() - t0
            if not sent_boot_key and elapsed > 2.5 and qmp_sock.exists():
                sent_boot_key = True
                try:
                    qmp_cmd(qmp_sock, {"execute": "send-key", "arguments": {"keys": [{"type": "qcode", "data": "down"}]}})
                    time.sleep(0.2)
                    qmp_cmd(qmp_sock, {"execute": "send-key", "arguments": {"keys": [{"type": "qcode", "data": "ret"}]}})
                except Exception:
                    pass

            if elapsed > 12.0 and qmp_sock.exists():
                try:
                    qmp_cmd(qmp_sock, {"execute": "screendump", "arguments": {"filename": str(ppm_path)}})
                    if ppm_path.exists():
                        w, h, nonblack, colors = parse_ppm_p6(ppm_path)
                        # ReactOS desktop / setup GUI has >= 640x480 and >20,000 non-black pixels with >= 6 distinct colors
                        # (FreeLoader text screen is 720x400 or 640x480 with only 2-3 colors)
                        if w >= 640 and h >= 480 and nonblack > 20000 and colors >= 6:
                            gui_ok = True
                            print(
                                f"[reactos_nt] REACTOS_NT_GUI_FRAMEBUFFER_PASS "
                                f"w={w} h={h} nonblack={nonblack} colors={colors}",
                                flush=True,
                            )
                            break
                except Exception:
                    pass
                time.sleep(2.0)

            if proc.poll() is not None:
                break
            time.sleep(0.25)

        serial_text = buf.decode("utf-8", errors="replace")
        if serial_text.strip():
            print(f"[reactos_nt] Serial bytes={len(serial_text)}", flush=True)
        assert gui_ok, f"ReactOS Win32k GUI framebuffer did not render:\n{serial_text[-1500:]}"
        print("[reactos_nt] REACTOS_NT_QEMU_PASS", flush=True)
        return 0
    finally:
        try:
            if qmp_sock.exists():
                qmp_cmd(qmp_sock, {"execute": "quit"})
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            os.close(master)
        except OSError:
            pass
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
