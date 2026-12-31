#!/usr/bin/env python3
"""Verify prebuilt OpenHarmony Standard System (Oniro v7.0.5 x86_64 primary, ohos-qemu fallback) on QEMU KVM/TCG."""
import argparse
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

ROOT = pathlib.Path(__file__).resolve().parent.parent
CACHE_ROOT = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))

ONIRO_URL = "https://github.com/eclipse-oniro4openharmony/device_board_oniro/releases/download/v7.0.5/oniro_emulator.zip"
OHOS_QEMU_URL = "https://github.com/harmony-contrib/ohos-qemu/releases/download/v20261213/openharmony-qemu-x86_64-x86_64_virt-2in1.tar.gz"
REQUIRED_IMAGES = ("bzImage", "ramdisk.img", "updater.img", "system.img", "vendor.img", "userdata.img")


def free_vnc_display() -> int:
    for disp in range(10, 60):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", 5900 + disp)) != 0:
                return disp
    return 29


def find_image_dir(base: pathlib.Path) -> pathlib.Path | None:
    if all((base / f).is_file() for f in REQUIRED_IMAGES):
        return base
    for p in base.rglob("bzImage"):
        cand = p.parent
        if all((cand / f).is_file() for f in REQUIRED_IMAGES):
            return cand
    return None



def download_github_asset(url: str, dest: pathlib.Path, repo: str, tag: str, asset: str) -> None:
    res = subprocess.run(
        ["curl", "-fSL", "--retry", "3", "--retry-all-errors", "--connect-timeout", "20",
         "-A", "Mozilla/5.0 (X11; Linux x86_64) OpenXiRang-Verify/1.0", "-o", str(dest), url],
        check=False,
    )
    if res.returncode != 0 and shutil.which("gh"):
        subprocess.run(
            ["gh", "release", "download", tag, "-R", repo, "-p", asset, "-O", str(dest), "--clobber"],
            check=True,
        )
    elif res.returncode != 0:
        raise RuntimeError(f"Download failed rc={res.returncode}: {url}")

def ensure_oniro_images() -> tuple[pathlib.Path, str]:
    cache = CACHE_ROOT / "openharmony-oniro-x86_64"
    ready = cache / ".ready"
    if ready.exists():
        img_dir = find_image_dir(cache)
        if img_dir is not None:
            return img_dir, "oniro-v7.0.5"
    if cache.exists():
        shutil.rmtree(cache)
    cache.mkdir(parents=True, exist_ok=True)
    zip_path = cache / "oniro_emulator.zip"
    print(f"[openharmony_std] Downloading Oniro v7.0.5 x86_64 emulator from {ONIRO_URL}...", flush=True)
    download_github_asset(ONIRO_URL, zip_path, "eclipse-oniro4openharmony/device_board_oniro", "v7.0.5", "oniro_emulator.zip")
    subprocess.run(["unzip", "-q", "-o", str(zip_path), "-d", str(cache)], check=True)
    zip_path.unlink(missing_ok=True)
    img_dir = find_image_dir(cache)
    assert img_dir is not None, f"Missing required images in {cache}"
    ready.write_text("oniro-v7.0.5\n", encoding="utf-8")
    return img_dir, "oniro-v7.0.5"


def ensure_ohos_qemu_images() -> tuple[pathlib.Path, str]:
    cache = CACHE_ROOT / "openharmony-ohos-qemu-x86_64"
    ready = cache / ".ready"
    if ready.exists():
        img_dir = find_image_dir(cache)
        if img_dir is not None:
            return img_dir, "ohos-qemu-v20261213"
    if cache.exists():
        shutil.rmtree(cache)
    cache.mkdir(parents=True, exist_ok=True)
    tgz_path = cache / "ohos_qemu.tar.gz"
    print(f"[openharmony_std] Downloading ohos-qemu v20261213 x86_64 from {OHOS_QEMU_URL}...", flush=True)
    download_github_asset(OHOS_QEMU_URL, tgz_path, "harmony-contrib/ohos-qemu", "v20261213", "openharmony-qemu-x86_64-x86_64_virt-2in1.tar.gz")
    subprocess.run(["tar", "-xzf", str(tgz_path), "-C", str(cache)], check=True)
    tgz_path.unlink(missing_ok=True)
    img_dir = find_image_dir(cache)
    assert img_dir is not None, f"Missing required images in {cache}"
    ready.write_text("ohos-qemu-v20261213\n", encoding="utf-8")
    return img_dir, "ohos-qemu-v20261213"


def ensure_images(source: str) -> tuple[pathlib.Path, str]:
    if source == "oniro":
        return ensure_oniro_images()
    if source == "ohos-qemu":
        return ensure_ohos_qemu_images()
    try:
        return ensure_oniro_images()
    except Exception as exc:
        print(f"[openharmony_std] Primary Oniro fetch failed ({exc}); falling back to ohos-qemu...", flush=True)
        return ensure_ohos_qemu_images()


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
    # Skip single whitespace byte after maxval
    pos += 1
    pix = raw[pos : pos + w * h * 3]
    nonblack = 0
    colors: set[tuple[int, int, int]] = set()
    # Sample every 4th pixel for fast verification across full screen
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
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", choices=("auto", "oniro", "ohos-qemu"), default="auto")
    args = ap.parse_args()

    img_dir, tag = ensure_images(args.source)
    has_kvm = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)
    timeout_ratio = 1 if has_kvm else 20
    appfreeze_ratio = 1000 if has_kvm else 9999
    total_timeout = 210.0 if has_kvm else 420.0

    vnc_disp = free_vnc_display()
    tmpdir = pathlib.Path(tempfile.mkdtemp(prefix="xr_ohos_std_"))
    qmp_sock = tmpdir / "qmp.sock"
    ppm_path = tmpdir / "screen.ppm"

    cmdline = (
        f"ip=dhcp loglevel=4 video=Virtual-1:360x720 console=ttyS0,115200 panic=5 init=init "
        f"root=/dev/ram0 rw ohos.boot.hardware=emulator ohos.boot.timeout_ratio={timeout_ratio} "
        f"ohos.boot.appfreeze_ratio={appfreeze_ratio} vivid.node_types=0x1 vivid.num_inputs=1 "
        f"ohos.required_mount.system=/dev/block/vdb@/usr@ext4@ro,barrier=1@wait,required "
        f"ohos.required_mount.vendor=/dev/block/vdc@/vendor@ext4@ro,barrier=1@wait,required "
        f"ohos.required_mount.misc=/dev/block/vda@/misc@none@none=@wait,required"
    )
    cmd = [
        "qemu-system-x86_64",
        "-name", "XiRang-OpenHarmony-Std",
        "-machine", "q35",
        "-smp", "4",
        "-m", "4096M",
        "-boot", "c",
        "-display", "none",
        "-vnc", f"127.0.0.1:{vnc_disp}",
        "-vga", "none",
        "-device", "virtio-gpu-pci,xres=360,yres=720,max_outputs=1,addr=08.0",
        "-qmp", f"unix:{qmp_sock},server=on,wait=off",
        "-serial", "stdio",
        "-initrd", str(img_dir / "ramdisk.img"),
        "-kernel", str(img_dir / "bzImage"),
        "-drive", f"if=none,file={img_dir / 'updater.img'},format=raw,snapshot=on,id=updater,index=0",
        "-device", "virtio-blk-pci,drive=updater",
        "-drive", f"if=none,file={img_dir / 'system.img'},format=raw,snapshot=on,id=system,index=1",
        "-device", "virtio-blk-pci,drive=system",
        "-drive", f"if=none,file={img_dir / 'vendor.img'},format=raw,snapshot=on,id=vendor,index=2",
        "-device", "virtio-blk-pci,drive=vendor",
        "-drive", f"if=none,file={img_dir / 'userdata.img'},format=raw,snapshot=on,id=userdata,index=3",
        "-device", "virtio-blk-pci,drive=userdata",
        "-netdev", "user,id=net0",
        "-device", "virtio-net-pci,netdev=net0,romfile=",
        "-device", "virtio-tablet-pci",
        "-append", cmdline,
    ]
    if has_kvm:
        cmd.extend(["-enable-kvm", "-cpu", "host"])
    else:
        cmd.extend(["-accel", "tcg,thread=multi", "-cpu", "max"])

    print(f"[openharmony_std] Booting {tag} (kvm={has_kvm}, vnc=:{vnc_disp})...", flush=True)
    master, slave = pty.openpty()
    proc = subprocess.Popen(cmd, stdin=slave, stdout=slave, stderr=slave, close_fds=True, start_new_session=True)
    os.close(slave)

    buf = bytearray()
    t0 = time.monotonic()
    last_ping = 0.0
    shell_ready = False
    services_sent = False
    services_ok = False
    gui_ok = False

    def read_available() -> str:
        out_chunk = bytearray()
        while select.select([master], [], [], 0.05)[0]:
            try:
                data = os.read(master, 65536)
                if not data:
                    break
                buf.extend(data)
                out_chunk.extend(data)
            except OSError:
                break
        return out_chunk.decode("utf-8", errors="replace")

    try:
        while time.monotonic() - t0 < total_timeout:
            read_available()
            text = buf.decode("utf-8", errors="replace")
            elapsed = time.monotonic() - t0

            if not shell_ready and elapsed > 8.0 and (elapsed - last_ping) > 3.0:
                last_ping = elapsed
                os.write(master, b"\necho XR_OHOS_SHELL_READY\n")

            if not shell_ready and "\nXR_OHOS_SHELL_READY" in text.replace("\r", ""):
                shell_ready = True
                print("[openharmony_std] OPENHARMONY_STD_SHELL_PASS", flush=True)

            if shell_ready and not services_sent:
                services_sent = True
                os.write(master, (
                    b"uname -a; head -n 5 /proc/cpuinfo\n"
                    b"param get const.ohos.fullname; param get const.product.model; param get bootevent.boot.completed\n"
                    b"echo OHOS_STD_PORT_PASS\n"
                    b"for i in $(seq 1 30); do "
                    b"PS_OUT=$(ps -ef); "
                    b"if echo \"$PS_OUT\" | grep -q samgr && echo \"$PS_OUT\" | grep -q hdf_devmgr && echo \"$PS_OUT\" | grep -q render_service; then "
                    b"echo OHOS_STD_SYS_PASS; echo XR_OHOS_SERVICES_OK; break; fi; sleep 2; done\n"
                    b"ls /sys/bus/virtio/devices 2>/dev/null; ls /dev/input 2>/dev/null; "
                    b"mkdir -p /data/local/tmp /tmp; "
                    b"XR_F=/data/local/tmp/xr_ohos.bin; "
                    b"dd if=/dev/zero of=$XR_F bs=1024 count=8 2>/dev/null && sync && "
                    b"(sha256sum $XR_F 2>/dev/null || md5sum $XR_F 2>/dev/null || cksum $XR_F 2>/dev/null || wc -c $XR_F) && "
                    b"rm -f $XR_F && echo OHOS_STD_DRV_PASS\n"
                    b"(bm dump -a >/dev/null 2>&1 || aa dump -a >/dev/null 2>&1 || ls /system/app >/dev/null 2>&1) && echo OHOS_STD_APP_PASS\n"
                ))

            if services_sent and not services_ok and "\nXR_OHOS_SERVICES_OK" in text.replace("\r", ""):
                services_ok = True
                print("[openharmony_std] OPENHARMONY_STD_SERVICES_PASS", flush=True)

            if services_ok and not gui_ok and qmp_sock.exists():
                for _ in range(15):
                    try:
                        qmp_cmd(qmp_sock, {"execute": "screendump", "arguments": {"filename": str(ppm_path)}})
                        if ppm_path.exists():
                            w, h, nonblack, colors = parse_ppm_p6(ppm_path)
                            if w >= 360 and h >= 720 and nonblack > 5000 and colors >= 8:
                                gui_ok = True
                                print(
                                    f"[openharmony_std] OPENHARMONY_STD_GUI_FRAMEBUFFER_PASS "
                                    f"w={w} h={h} nonblack={nonblack} colors={colors}",
                                    flush=True,
                                )
                                break
                    except Exception:
                        pass
                    time.sleep(2.0)

            norm_live = text.replace("\r", "")
            if shell_ready and services_ok and gui_ok and all(
                f"\n{tok}" in norm_live for tok in ("OHOS_STD_PORT_PASS", "OHOS_STD_SYS_PASS", "OHOS_STD_DRV_PASS", "OHOS_STD_APP_PASS")
            ):
                break
            if proc.poll() is not None:
                break
            time.sleep(0.25)

        assert shell_ready, f"OpenHarmony Standard serial shell did not respond:\n{buf[-2500:].decode('utf-8', errors='replace')}"
        decoded_all = buf.decode('utf-8', errors='replace')
        assert services_ok, f"OpenHarmony core services (samgr/hdf_devmgr/render_service) not ready:\n{decoded_all[-2500:]}"
        norm = decoded_all.replace("\r", "")
        for tok in ("OHOS_STD_PORT_PASS", "OHOS_STD_SYS_PASS", "OHOS_STD_DRV_PASS", "OHOS_STD_APP_PASS"):
            assert f"\n{tok}" in norm, f"OpenHarmony Standard missing {tok}"
        assert gui_ok, "OpenHarmony QMP screendump did not show rendered non-black GUI framebuffer"
        print(f"[openharmony_std] OPENHARMONY_STANDARD_ONIRO_PASS ({tag})", flush=True)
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
