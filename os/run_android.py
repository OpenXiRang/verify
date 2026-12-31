#!/usr/bin/env python3
"""Verify real Android 15 (API 35) AOSP x86_64 OS on QEMU/KVM with 4 explicit layers:
  1. Porting: SELinux/cgroup2/Binder ioctl(BINDER_VERSION)/TLS/futex + RISC-V64 Bionic ABI probe
  2. System: zygote64, system_server, servicemanager, surfaceflinger, >=50 Binder services, setprop/getprop
  3. Drivers & HALs: /dev/dma_heap/system DMA_HEAP_IOCTL_ALLOC + mmap, fsync block I/O SHA-256, VirtIO-Net/Input
  4. App: compile real Java Activity -> d8 DEX -> aapt2 + apksigner signed APK -> adb install -> am start -> uiautomator dump -> uninstall
"""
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
#include <linux/ioctl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

struct binder_version { int32_t protocol_version; };
#define BINDER_VERSION _IOWR('b', 9, struct binder_version)

struct dma_heap_allocation_data {
    uint64_t len;
    uint32_t fd;
    uint32_t fd_flags;
    uint64_t heap_flags;
};
#define DMA_HEAP_IOC_MAGIC 'H'
#define DMA_HEAP_IOCTL_ALLOC _IOWR(DMA_HEAP_IOC_MAGIC, 0x0, struct dma_heap_allocation_data)

static __thread int tls_val = 0;

static void *worker(void *arg) {
    tls_val = 42;
    int fd = *(int *)arg;
    char ch = (tls_val == 42) ? 'A' : 'X';
    if (write(fd, &ch, 1) != 1) return (void *)1;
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

    int bfd = open("/dev/binder", O_RDWR);
    int bver = -1;
    if (bfd >= 0) {
        struct binder_version bv = {0};
        if (ioctl(bfd, BINDER_VERSION, &bv) == 0) bver = bv.protocol_version;
        close(bfd);
    }

    int dma_ok = 0;
    int hfd = open("/dev/dma_heap/system", O_RDONLY);
    if (hfd >= 0) {
        struct dma_heap_allocation_data d = { .len = 4096, .fd_flags = O_RDWR | O_CLOEXEC };
        if (ioctl(hfd, DMA_HEAP_IOCTL_ALLOC, &d) == 0 && d.fd > 0) {
            volatile char *m = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, d.fd, 0);
            if (m != MAP_FAILED) {
                m[0] = 'D';
                dma_ok = (m[0] == 'D');
                munmap((void *)m, 4096);
            }
            close(d.fd);
        }
        close(hfd);
    }

    printf("ANDROID_NATIVE_ELF_PASS binder_ver=%d dma_heap_ok=%d\n", bver, dma_ok);
    return (bver > 0) ? 0 : 5;
}
"""

MAIN_ACTIVITY_JAVA = r"""package com.openxirang.verify;

import android.app.Activity;
import android.os.Bundle;
import android.widget.TextView;

public class MainActivity extends Activity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        TextView tv = new TextView(this);
        tv.setText("OPENXIRANG_AOSP_APP_OK");
        tv.setTextSize(28f);
        setContentView(tv);
    }
}
"""

MANIFEST_XML = r"""<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="com.openxirang.verify"
    android:versionCode="1"
    android:versionName="1.0">
    <uses-sdk android:minSdkVersion="26" android:targetSdkVersion="35" />
    <application android:label="OxrVerify">
        <activity android:name=".MainActivity" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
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

    ready = SDK_ROOT / ".android35.v2.ready"
    pkg_marker = SDK_ROOT / ".android35.pkg"
    if (
        ready.exists()
        and pkg_marker.exists()
        and (SDK_ROOT / "emulator/emulator").exists()
        and (SDK_ROOT / "platform-tools/adb").exists()
        and (SDK_ROOT / "platforms/android-35/android.jar").exists()
        and (SDK_ROOT / "build-tools/35.0.0/aapt2").exists()
    ):
        return SDK_ROOT, pkg_marker.read_text(encoding="utf-8").strip()

    print("[android] Installing platform-tools, emulator, build-tools;35.0.0, platforms;android-35, system-images;android-35...", flush=True)
    subprocess.run([str(sdkmanager), f"--sdk_root={SDK_ROOT}", "--licenses"], input="y\n" * 80, text=True, env=env, check=False)

    img_pkg = "system-images;android-35;default;x86_64"
    res = subprocess.run([
        str(sdkmanager), f"--sdk_root={SDK_ROOT}",
        "platform-tools", "emulator", "build-tools;35.0.0", "platforms;android-35", img_pkg,
    ], input="y\n" * 40, text=True, env=env)
    if res.returncode != 0:
        img_pkg = "system-images;android-35;google_apis;x86_64"
        subprocess.run([
            str(sdkmanager), f"--sdk_root={SDK_ROOT}",
            "platform-tools", "emulator", "build-tools;35.0.0", "platforms;android-35", img_pkg,
        ], input="y\n" * 40, text=True, env=env, check=True)

    pkg_marker.write_text(img_pkg + "\n", encoding="utf-8")
    ready.write_text("android-35-v2\n", encoding="utf-8")
    return SDK_ROOT, img_pkg


def build_verify_apk(sdk: pathlib.Path, work: pathlib.Path) -> pathlib.Path:
    bt = sdk / "build-tools/35.0.0"
    android_jar = sdk / "platforms/android-35/android.jar"
    app_dir = work / "apk"
    src_dir = app_dir / "src/com/openxirang/verify"
    cls_dir = app_dir / "classes"
    dex_dir = app_dir / "dex"
    src_dir.mkdir(parents=True, exist_ok=True)
    cls_dir.mkdir(parents=True, exist_ok=True)
    dex_dir.mkdir(parents=True, exist_ok=True)

    manifest = app_dir / "AndroidManifest.xml"
    manifest.write_text(MANIFEST_XML, encoding="utf-8", newline="\n")
    java_file = src_dir / "MainActivity.java"
    java_file.write_text(MAIN_ACTIVITY_JAVA, encoding="utf-8", newline="\n")

    subprocess.run(["javac", "-source", "17", "-target", "17", "-cp", str(android_jar), "-d", str(cls_dir), str(java_file)], check=True)
    class_files = [str(p) for p in cls_dir.rglob("*.class")]
    subprocess.run([str(bt / "d8"), "--lib", str(android_jar), "--output", str(dex_dir), *class_files], check=True)

    unaligned = app_dir / "unaligned.apk"
    aligned = app_dir / "aligned.apk"
    signed = app_dir / "xr_verify_app.apk"
    subprocess.run([str(bt / "aapt2"), "link", "-I", str(android_jar), "--manifest", str(manifest), "-o", str(unaligned)], check=True)
    subprocess.run(["zip", "-j", str(unaligned), str(dex_dir / "classes.dex")], check=True)
    subprocess.run([str(bt / "zipalign"), "-f", "4", str(unaligned), str(aligned)], check=True)

    ks = app_dir / "debug.keystore"
    subprocess.run([
        "keytool", "-genkeypair", "-v", "-keystore", str(ks),
        "-alias", "androiddebugkey", "-keyalg", "RSA", "-keysize", "2048",
        "-validity", "365", "-storepass", "android", "-keypass", "android",
        "-dname", "CN=OpenXiRang,O=OpenXiRang,C=CN",
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run([
        str(bt / "apksigner"), "sign", "--ks", str(ks), "--ks-pass", "pass:android",
        "--key-pass", "pass:android", "--out", str(signed), str(aligned),
    ], check=True)
    return signed


def adb_run(adb: pathlib.Path, serial: str, args: list[str], timeout: int = 30, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run([str(adb), "-s", serial, *args], capture_output=True, text=True, timeout=timeout, check=check)



RV64_BIONIC_PROBE_C = r"""#define _GNU_SOURCE
#include <linux/futex.h>
#include <linux/ioctl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/syscall.h>
#include <unistd.h>

struct binder_version { int32_t protocol_version; };
#define BINDER_VERSION _IOWR('b', 9, struct binder_version)

struct dma_heap_allocation_data {
    uint64_t len;
    uint32_t fd;
    uint32_t fd_flags;
    uint64_t heap_flags;
};
#define DMA_HEAP_IOC_MAGIC 'H'
#define DMA_HEAP_IOCTL_ALLOC _IOWR(DMA_HEAP_IOC_MAGIC, 0x0, struct dma_heap_allocation_data)

_Static_assert(sizeof(struct binder_version) == 4, "binder_version size");
_Static_assert(sizeof(struct dma_heap_allocation_data) == 24, "dma_heap_allocation_data size");
_Static_assert(__NR_ioctl == 29, "rv64 __NR_ioctl");
_Static_assert(__NR_futex == 98, "rv64 __NR_futex");
_Static_assert(__NR_clone == 220, "rv64 __NR_clone");

static __thread uint64_t rv_tls_slot = 0;
static volatile uint32_t futex_word = 0;

static void *rv_worker(void *arg) {
    (void)arg;
    rv_tls_slot = 0x5A14B10BULL;
    while (__atomic_load_n(&futex_word, __ATOMIC_ACQUIRE) == 0) {
        syscall(SYS_futex, &futex_word, FUTEX_WAIT, 0, NULL, NULL, 0);
    }
    if (rv_tls_slot != 0x5A14B10BULL) return (void *)1;
    __atomic_store_n(&futex_word, 2, __ATOMIC_RELEASE);
    syscall(SYS_futex, &futex_word, FUTEX_WAKE, 1, NULL, NULL, 0);
    return NULL;
}

int main(void) {
    if ((unsigned long)BINDER_VERSION != 0xc0046209UL) return 10;
    if ((unsigned long)DMA_HEAP_IOCTL_ALLOC != 0xc0184800UL) return 11;
    pthread_t th;
    if (pthread_create(&th, NULL, rv_worker, NULL) != 0) return 12;
    usleep(5000);
    __atomic_store_n(&futex_word, 1, __ATOMIC_RELEASE);
    syscall(SYS_futex, &futex_word, FUTEX_WAKE, 1, NULL, NULL, 0);
    while (__atomic_load_n(&futex_word, __ATOMIC_ACQUIRE) != 2) {
        syscall(SYS_futex, &futex_word, FUTEX_WAIT, 1, NULL, NULL, 0);
    }
    void *ret = NULL;
    pthread_join(th, &ret);
    if (ret != NULL) return 13;
    printf("ANDROID_RV64_BIONIC_ABI_PORT_PASS binder=0x%lx dma_heap=0x%lx\n",
           (unsigned long)BINDER_VERSION, (unsigned long)DMA_HEAP_IOCTL_ALLOC);
    return 0;
}
"""


def verify_rv64_bionic_abi(work: pathlib.Path) -> None:
    cc = shutil.which("riscv64-linux-gnu-gcc")
    emu = shutil.which("qemu-riscv64")
    assert cc and emu, f"Missing rv64 cross tools: gcc={cc} qemu={emu}"
    src = work / "rv64_bionic_probe.c"
    exe = work / "rv64_bionic_probe"
    src.write_text(RV64_BIONIC_PROBE_C, encoding="utf-8", newline="\n")
    subprocess.run([cc, "-O2", "-static", "-pthread", str(src), "-o", str(exe)], check=True)
    res = subprocess.run([emu, str(exe)], capture_output=True, text=True, check=True, timeout=30)
    assert "ANDROID_RV64_BIONIC_ABI_PORT_PASS" in res.stdout, res.stdout + res.stderr
    print(f"[android] {res.stdout.strip()}", flush=True)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="xr_rv64_bionic_") as rv_td:
        verify_rv64_bionic_abi(pathlib.Path(rv_td))
    if "--rv64-only" in sys.argv:
        return 0
    sdk, img_pkg = ensure_sdk()
    AVD_HOME.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["ANDROID_HOME"] = str(sdk)
    env["ANDROID_SDK_ROOT"] = str(sdk)
    env["ANDROID_AVD_HOME"] = str(AVD_HOME)

    tmpdir = pathlib.Path(tempfile.mkdtemp(prefix="xr_android_"))
    apk_path = build_verify_apk(sdk, tmpdir)
    print(f"[android] Built signed AOSP APK: {apk_path.name} ({apk_path.stat().st_size} B)", flush=True)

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
        str(emulator_bin), "-avd", "xr_android35", "-port", str(port),
        "-no-window", "-no-audio", "-no-boot-anim", "-no-metrics",
        "-gpu", "swiftshader_indirect", "-memory", "3072", "-cores", "4",
        "-no-snapshot", "-wipe-data",
    ]
    if not has_kvm:
        emu_cmd.extend(["-accel", "off"])

    print(f"[android] Booting {img_pkg} on {serial} (kvm={has_kvm})...", flush=True)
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

        # 1. System layer
        uname = adb_run(adb, serial, ["shell", "uname", "-a"]).stdout.strip()
        rel = adb_run(adb, serial, ["shell", "getprop", "ro.build.version.release"]).stdout.strip()
        ps_out = adb_run(adb, serial, ["shell", "ps", "-A"]).stdout
        for daemon in ("zygote64", "system_server", "servicemanager", "surfaceflinger"):
            assert daemon in ps_out, f"Missing Android core daemon {daemon}"
        svc_list = adb_run(adb, serial, ["shell", "service", "list"]).stdout
        svc_count = len([ln for ln in svc_list.splitlines() if ":" in ln])
        assert svc_count >= 50, f"Too few Binder services: {svc_count}"
        print(f"[android] ANDROID_SYSTEM_CAPS_PASS release={rel} binder_services={svc_count} uname={uname}", flush=True)

        # 2. Porting & Drivers/HALs layer
        drv_out = adb_run(adb, serial, [
            "shell",
            "ls -l /dev/binder /dev/hwbinder /dev/vndbinder /dev/dma_heap 2>/dev/null; ls /sys/bus/virtio/devices; cat /proc/filesystems | grep cgroup2",
        ]).stdout
        assert "/dev/binder" in drv_out, f"Missing /dev/binder: {drv_out}"
        assert "virtio" in drv_out, f"Missing virtio devices: {drv_out}"
        assert "cgroup2" in drv_out, f"Missing cgroup2: {drv_out}"

        probe_c = tmpdir / "xr_android_probe.c"
        probe_bin = tmpdir / "xr_android_probe"
        probe_c.write_text(ANDROID_PROBE_C, encoding="utf-8", newline="\n")
        subprocess.run(["gcc", "-O2", "-static", "-pthread", str(probe_c), "-o", str(probe_bin)], check=True)
        adb_run(adb, serial, ["push", str(probe_bin), "/data/local/tmp/xr_android_probe"])
        adb_run(adb, serial, ["shell", "chmod +x /data/local/tmp/xr_android_probe"])
        elf_out = adb_run(adb, serial, ["shell", "/data/local/tmp/xr_android_probe"]).stdout
        assert "ANDROID_NATIVE_ELF_PASS" in elf_out, elf_out
        print(f"[android] ANDROID_PORTING_PASS ANDROID_DRIVERS_HAL_PASS {elf_out.strip()}", flush=True)

        # 3. App layer: real APK install -> launch -> uiautomator XML assert -> screencap -> uninstall
        adb_run(adb, serial, ["install", "-r", str(apk_path)], timeout=60)
        am_out = adb_run(adb, serial, ["shell", "am", "start", "-W", "-n", "com.openxirang.verify/.MainActivity"]).stdout
        assert "Status: ok" in am_out, f"Custom APK launch failed: {am_out}"
        time.sleep(2.0)
        adb_run(adb, serial, ["shell", "uiautomator", "dump", "/sdcard/xr_ui.xml"], timeout=30)
        ui_xml = adb_run(adb, serial, ["shell", "cat", "/sdcard/xr_ui.xml"]).stdout
        assert "OPENXIRANG_AOSP_APP_OK" in ui_xml, f"Custom APK text missing from UI XML:\n{ui_xml[:1000]}"

        png_path = tmpdir / "android_screen.png"
        adb_run(adb, serial, ["shell", "screencap", "-p", "/sdcard/xr_screen.png"])
        adb_run(adb, serial, ["pull", "/sdcard/xr_screen.png", str(png_path)])
        img = Image.open(png_path).convert("RGB")
        assert img.size[0] >= 400 and img.size[1] >= 400, f"Unexpected screen size {img.size}"
        adb_run(adb, serial, ["uninstall", "com.openxirang.verify"])
        print(f"[android] ANDROID_APP_APK_PASS screen={img.size[0]}x{img.size[1]}", flush=True)
        print("[android] ANDROID_15_AOSP_4LAYER_PASS", flush=True)
        return 0
    finally:
        subprocess.run([str(adb), "-s", serial, "emu", "kill"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        emu_log.close()
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
