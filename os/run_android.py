#!/usr/bin/env python3
"""Verify real Android 15 (API 35) x86_64 OS on QEMU/KVM: Binder, HALs, static ELF, Settings Activity, and SurfaceFlinger screencap."""
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from PIL import Image

CACHE_ROOT = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
SDK_ROOT = CACHE_ROOT / "android-sdk"
AVD_HOME = CACHE_ROOT / "android-avd"
CMDLINETOOLS_URL = "https://dl.google.com/android/repository/commandlinetools-linux-15859902_latest.zip"

ANDROID_PROBE_C = r"""#define _GNU_SOURCE
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>

static void *worker(void *arg) {
    int fd = *(int *)arg;
    const char *msg = "A";
    if (write(fd, msg, 1) != 1) return (void *)1;
    return NULL;
}

int main(void) {
    int pfd[2];
    if (pipe(pfd) != 0) return 1;
    pthread_t th;
    if (pthread_create(&th, NULL, worker, &pfd[1]) != 0) return 2;
    char ch = 0;
    if (read(pfd[0], &ch, 1) != 1 || ch != 'A') return 3;
    pthread_join(th, NULL);
    close(pfd[0]);
    close(pfd[1]);

    void *mem = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (mem == MAP_FAILED) return 4;
    ((volatile char *)mem)[0] = 'Z';
    munmap(mem, 4096);

    int bfd = open("/dev/binder", O_RDWR);
    int binder_ok = (bfd >= 0);
    if (bfd >= 0) close(bfd);
    printf("ANDROID_NATIVE_ELF_PASS binder_open=%d\n", binder_ok);
    return binder_ok ? 0 : 5;
}
"""


def free_emulator_port() -> int:
    for port in range(5554, 5584, 2):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s1, socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s2:
            if s1.connect_ex(("127.0.0.1", port)) != 0 and s2.connect_ex(("127.0.0.1", port + 1)) != 0:
                return port
    return 5560


def ensure_sdk() -> tuple[pathlib.Path, str]:
    latest = SDK_ROOT / "cmdline-tools/latest"
    sdkmanager = latest / "bin/sdkmanager"
    if not sdkmanager.exists():
        SDK_ROOT.mkdir(parents=True, exist_ok=True)
        tmp_zip = SDK_ROOT / "cmdlinetools.zip"
        tmp_ext = SDK_ROOT / "cmdline-tools/_extract"
        if tmp_ext.exists():
            shutil.rmtree(tmp_ext)
        tmp_ext.mkdir(parents=True, exist_ok=True)
        print(f"[android] Downloading Android cmdline-tools from {CMDLINETOOLS_URL}...", flush=True)
        subprocess.run(["curl", "-fSL", "--retry", "3", "--connect-timeout", "20", "-o", str(tmp_zip), CMDLINETOOLS_URL], check=True)
        subprocess.run(["unzip", "-q", "-o", str(tmp_zip), "-d", str(tmp_ext)], check=True)
        tmp_zip.unlink(missing_ok=True)
        latest.parent.mkdir(parents=True, exist_ok=True)
        if latest.exists():
            shutil.rmtree(latest)
        extracted_sub = tmp_ext / "cmdline-tools"
        shutil.move(str(extracted_sub if extracted_sub.exists() else tmp_ext), str(latest))
        shutil.rmtree(tmp_ext, ignore_errors=True)

    env = os.environ.copy()
    env["ANDROID_HOME"] = str(SDK_ROOT)
    env["ANDROID_SDK_ROOT"] = str(SDK_ROOT)

    ready = SDK_ROOT / ".android35.ready"
    pkg_marker = SDK_ROOT / ".android35.pkg"
    if ready.exists() and pkg_marker.exists() and (SDK_ROOT / "emulator/emulator").exists() and (SDK_ROOT / "platform-tools/adb").exists():
        return SDK_ROOT, pkg_marker.read_text(encoding="utf-8").strip()

    print("[android] Accepting Android SDK licenses & installing platform-tools, emulator, system-images;android-35...", flush=True)
    subprocess.run([str(sdkmanager), f"--sdk_root={SDK_ROOT}", "--licenses"], input="y\n" * 60, text=True, env=env, check=False)

    img_pkg = "system-images;android-35;default;x86_64"
    res = subprocess.run([
        str(sdkmanager), f"--sdk_root={SDK_ROOT}",
        "platform-tools", "emulator", img_pkg,
    ], input="y\n" * 20, text=True, env=env)
    if res.returncode != 0:
        img_pkg = "system-images;android-35;google_apis;x86_64"
        subprocess.run([
            str(sdkmanager), f"--sdk_root={SDK_ROOT}",
            "platform-tools", "emulator", img_pkg,
        ], input="y\n" * 20, text=True, env=env, check=True)

    pkg_marker.write_text(img_pkg + "\n", encoding="utf-8")
    ready.write_text("android-35\n", encoding="utf-8")
    return SDK_ROOT, img_pkg


def adb_run(adb: pathlib.Path, serial: str, args: list[str], timeout: int = 30, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run([str(adb), "-s", serial, *args], capture_output=True, text=True, timeout=timeout, check=check)


def main() -> int:
    sdk, img_pkg = ensure_sdk()
    AVD_HOME.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["ANDROID_HOME"] = str(sdk)
    env["ANDROID_SDK_ROOT"] = str(sdk)
    env["ANDROID_AVD_HOME"] = str(AVD_HOME)

    avdmanager = sdk / "cmdline-tools/latest/bin/avdmanager"
    emulator_bin = sdk / "emulator/emulator"
    adb = sdk / "platform-tools/adb"

    avd_cmd = [str(avdmanager), "create", "avd", "--force", "-n", "xr_android35", "-k", img_pkg]
    r = subprocess.run([*avd_cmd, "-d", "pixel_6"], input="no\n", text=True, env=env, capture_output=True)
    if r.returncode != 0:
        subprocess.run(avd_cmd, input="no\n", text=True, env=env, check=True)

    has_kvm = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)
    port = free_emulator_port()
    serial = f"emulator-{port}"
    emu_cmd = [
        str(emulator_bin),
        "-avd", "xr_android35",
        "-port", str(port),
        "-no-window",
        "-no-audio",
        "-no-boot-anim",
        "-no-metrics",
        "-gpu", "swiftshader_indirect",
        "-memory", "3072",
        "-cores", "4",
        "-no-snapshot",
        "-wipe-data",
    ]
    if not has_kvm:
        emu_cmd.extend(["-accel", "off"])

    print(f"[android] Booting {img_pkg} on {serial} (kvm={has_kvm})...", flush=True)
    tmpdir = pathlib.Path(tempfile.mkdtemp(prefix="xr_android_"))
    emu_log = open(tmpdir / "emulator.log", "w", encoding="utf-8")
    proc = subprocess.Popen(emu_cmd, env=env, stdout=emu_log, stderr=subprocess.STDOUT, start_new_session=True)

    try:
        subprocess.run([str(adb), "-s", serial, "wait-for-device"], env=env, timeout=180, check=True)
        t0 = time.monotonic()
        booted = False
        while time.monotonic() - t0 < 240:
            res = subprocess.run([str(adb), "-s", serial, "shell", "getprop", "sys.boot_completed"], capture_output=True, text=True, env=env)
            if res.stdout.strip() == "1":
                booted = True
                break
            if proc.poll() is not None:
                break
            time.sleep(2.0)
        assert booted, f"Android boot_completed timeout:\n{(tmpdir / 'emulator.log').read_text(errors='replace')[-2000:]}"

        # 1. System capabilities
        uname = adb_run(adb, serial, ["shell", "uname", "-a"]).stdout.strip()
        rel = adb_run(adb, serial, ["shell", "getprop", "ro.build.version.release"]).stdout.strip()
        ps_out = adb_run(adb, serial, ["shell", "ps", "-A"]).stdout
        for daemon in ("zygote64", "system_server", "servicemanager", "surfaceflinger"):
            assert daemon in ps_out, f"Missing Android core daemon {daemon}"
        svc_list = adb_run(adb, serial, ["shell", "service", "list"]).stdout
        svc_count = len([ln for ln in svc_list.splitlines() if ":" in ln])
        assert svc_count >= 50, f"Too few Binder services: {svc_count}"
        print(f"[android] ANDROID_SYSTEM_CAPS_PASS release={rel} binder_services={svc_count} uname={uname}", flush=True)

        # 2. Drivers & HALs
        drv_out = adb_run(adb, serial, [
            "shell",
            "ls -l /dev/binder /dev/hwbinder /dev/vndbinder /dev/dma_heap /dev/ashmem 2>/dev/null; ls /sys/bus/virtio/devices",
        ]).stdout
        assert "/dev/binder" in drv_out, f"Missing /dev/binder: {drv_out}"
        assert ("/dev/hwbinder" in drv_out or "/dev/vndbinder" in drv_out), f"Missing hw/vndbinder: {drv_out}"
        assert "virtio" in drv_out, f"Missing virtio devices: {drv_out}"
        print("[android] ANDROID_DRIVERS_HAL_PASS", flush=True)

        # 3. Native static x86_64 ELF probe
        probe_c = tmpdir / "xr_android_probe.c"
        probe_bin = tmpdir / "xr_android_probe"
        probe_c.write_text(ANDROID_PROBE_C, encoding="utf-8")
        subprocess.run(["gcc", "-O2", "-static", "-pthread", str(probe_c), "-o", str(probe_bin)], check=True)
        adb_run(adb, serial, ["push", str(probe_bin), "/data/local/tmp/xr_android_probe"])
        adb_run(adb, serial, ["shell", "chmod +x /data/local/tmp/xr_android_probe && /data/local/tmp/xr_android_probe"])
        elf_out = adb_run(adb, serial, ["shell", "/data/local/tmp/xr_android_probe"]).stdout
        assert "ANDROID_NATIVE_ELF_PASS" in elf_out, elf_out
        print(f"[android] {elf_out.strip()}", flush=True)

        # 4. Packages, WebView & Settings Activity launch
        pkgs = adb_run(adb, serial, ["shell", "pm", "list", "packages"]).stdout
        assert "com.android.settings" in pkgs, "Missing com.android.settings"
        assert "webview" in pkgs.lower(), "Missing WebView package"
        am_out = adb_run(adb, serial, ["shell", "am", "start", "-W", "-n", "com.android.settings/.Settings"]).stdout
        assert "Status: ok" in am_out, f"Settings Activity launch failed: {am_out}"
        adb_run(adb, serial, ["shell", "input", "keyevent", "KEYCODE_DPAD_DOWN"])
        time.sleep(1.5)
        print("[android] ANDROID_APP_ACTIVITY_PASS", flush=True)


        # 4b. /proc/interrupts delta across real input tap/swipe + native EVM HTTP suite
        def _irq_sum() -> int:
            txt = adb_run(adb, serial, ["shell", "cat /proc/interrupts"]).stdout
            tot = 0
            for ln in txt.splitlines()[1:]:
                for tok in ln.split()[1:]:
                    if tok.isdigit():
                        tot += int(tok)
                    else:
                        break
            return tot

        irq0 = _irq_sum()
        adb_run(adb, serial, ["shell", "input tap 540 800 && input swipe 540 1200 540 400 200"])
        time.sleep(1.0)
        irq1 = _irq_sum()
        assert irq1 > irq0, f"Android interrupts did not advance: {irq0} -> {irq1}"
        print(f"[android] ANDROID_IRQ_INPUT_DELTA_PASS {irq0}->{irq1}", flush=True)

        evm_src = pathlib.Path(__file__).resolve().parent.parent / "apps/evm_http_suite.c"
        evm_bin = tmpdir / "evm_http_android"
        subprocess.run(["gcc", "-O2", "-static", "-pthread", str(evm_src), "-o", str(evm_bin)], check=True)
        adb_run(adb, serial, ["push", str(evm_bin), "/data/local/tmp/evm_http_suite"])
        adb_run(adb, serial, ["shell", "chmod +x /data/local/tmp/evm_http_suite"])
        evm_out = adb_run(adb, serial, ["shell", "/data/local/tmp/evm_http_suite"], timeout=45).stdout
        for tok in ("KECCAK256_VECTORS_PASS", "EVM_ERC20_DEPLOY_TRANSFER_REVERT_PASS", "HTTP_JSONRPC_EVM_PASS", "EVM_HTTP_FULLSTACK_PASS"):
            assert tok in evm_out, f"Android EVM HTTP missing {tok}: {evm_out}"
        print("[android] ANDROID_EVM_HTTP_PASS", flush=True)

        # 5. Real SurfaceFlinger screencap pixel verification
        png_path = tmpdir / "screen.png"
        sc = subprocess.run([str(adb), "-s", serial, "exec-out", "screencap", "-p"], capture_output=True, env=env, check=True)
        png_path.write_bytes(sc.stdout)
        im = Image.open(png_path).convert("RGB")
        w, h = im.size
        pixels = im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata()
        nonblack = 0
        colors: set[tuple[int, int, int]] = set()
        for idx, (r, g, b) in enumerate(pixels):
            if idx % 8 != 0:
                continue
            if r + g + b > 30:
                nonblack += 1
            if len(colors) < 64:
                colors.add((r >> 4, g >> 4, b >> 4))
        nonblack_est = nonblack * 8
        assert w >= 320 and h >= 480 and nonblack_est > 20000 and len(colors) >= 10, (
            f"Android screencap unexpected: {w}x{h} nonblack={nonblack_est} colors={len(colors)}"
        )
        print(f"[android] ANDROID_GUI_SCREENCAP_PASS w={w} h={h} nonblack={nonblack_est} colors={len(colors)}", flush=True)
        print("[android] ANDROID_15_ALL_PASS", flush=True)
        return 0
    finally:
        subprocess.run([str(adb), "-s", serial, "emu", "kill"], env=env, capture_output=True, timeout=15)
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        emu_log.close()
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
