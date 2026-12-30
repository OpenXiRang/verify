#!/usr/bin/env python3
"""Verify seL4 Microkit SDK 2.4.0 (BSD-2-Clause, LionsOS foundation) on qemu-system-riscv64 with 2 isolated PDs."""
import os
import pathlib
import select
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
SDK_VER = "2.4.0"
SDK_URL = f"https://github.com/seL4/microkit/releases/download/{SDK_VER}/microkit-sdk-{SDK_VER}-linux-x86-64.tar.gz"

SYSTEM_XML = r"""<?xml version="1.0" encoding="UTF-8"?>
<system>
    <memory_region name="ipc_shm" size="0x1000" />
    <protection_domain name="server_pd" priority="200">
        <program_image path="server_pd.elf" />
        <map mr="ipc_shm" vaddr="0x4_000_000" perms="rw" setvar_vaddr="shm_base" />
    </protection_domain>
    <protection_domain name="client_pd" priority="100">
        <program_image path="client_pd.elf" />
        <map mr="ipc_shm" vaddr="0x4_000_000" perms="rw" setvar_vaddr="shm_base" />
    </protection_domain>
    <channel>
        <end pd="client_pd" id="1" />
        <end pd="server_pd" id="1" />
    </channel>
</system>
"""

SERVER_C = r"""
#include <stdint.h>
#include <microkit.h>

volatile uintptr_t shm_base;

void init(void) {
    microkit_dbg_puts("[microkit] server_pd ready\n");
}

void notified(microkit_channel ch) {
    if (ch == 1) {
        volatile uint32_t *shm = (volatile uint32_t *)shm_base;
        uint32_t req = shm[0];
        shm[1] = req ^ 0xA5A5A5A5U;
        microkit_notify(1);
    }
}
"""

CLIENT_C = r"""
#include <stdint.h>
#include <microkit.h>

volatile uintptr_t shm_base;

void init(void) {
    volatile uint32_t *shm = (volatile uint32_t *)shm_base;
    shm[0] = 0x5E14CAFEU;
    shm[1] = 0;
    microkit_notify(1);
}

void notified(microkit_channel ch) {
    if (ch == 1) {
        volatile uint32_t *shm = (volatile uint32_t *)shm_base;
        if (shm[1] == (0x5E14CAFEU ^ 0xA5A5A5A5U)) {
            microkit_dbg_puts("SEL4_MICROKIT_PD_PASS\n");
        } else {
            microkit_dbg_puts("SEL4_MICROKIT_PD_FAIL\n");
        }
    }
}
"""


def ensure_sdk(cache_root: pathlib.Path) -> pathlib.Path:
    sdk_dir = cache_root / "microkit" / f"microkit-sdk-{SDK_VER}"
    if (sdk_dir / "bin/microkit").exists():
        return sdk_dir
    base = cache_root / "microkit"
    base.mkdir(parents=True, exist_ok=True)
    tgz = base / "sdk.tar.gz"
    req = urllib.request.Request(SDK_URL, headers={"User-Agent": "OpenXiRang-Verify/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp, tgz.open("wb") as out:
        shutil.copyfileobj(resp, out)
    with tarfile.open(tgz, "r:gz") as tf:
        tf.extractall(base)
    tgz.unlink(missing_ok=True)
    return sdk_dir


def main() -> int:
    cache_root = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
    sdk_dir = ensure_sdk(cache_root)
    board_dir = sdk_dir / "board/qemu_virt_riscv64/debug"
    inc_dir = board_dir / "include"
    lib_dir = board_dir / "lib"

    work = ROOT / "build/sel4_microkit"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    (work / "system.xml").write_text(SYSTEM_XML, encoding="utf-8", newline="\n")
    (work / "server_pd.c").write_text(SERVER_C, encoding="utf-8", newline="\n")
    (work / "client_pd.c").write_text(CLIENT_C, encoding="utf-8", newline="\n")

    cflags = [
        "riscv64-unknown-elf-gcc",
        "-march=rv64imafdc_zicsr", "-mabi=lp64d",
        "-O2", "-ffreestanding", "-nostdlib", "-fno-pic", "-fno-pie",
        "-mcmodel=medany",
        f"-I{inc_dir}",
    ]
    for name in ("server_pd", "client_pd"):
        obj = work / f"{name}.o"
        elf = work / f"{name}.elf"
        subprocess.run(cflags + ["-c", str(work / f"{name}.c"), "-o", str(obj)], check=True)
        subprocess.run([
            "riscv64-unknown-elf-ld",
            "-T", str(lib_dir / "microkit.ld"),
            str(obj),
            str(lib_dir / "libmicrokit.a"),
            "-o", str(elf),
        ], check=True)

    loader_img = work / "loader.img"
    report_txt = work / "report.txt"
    subprocess.run([
        str(sdk_dir / "bin/microkit"),
        str(work / "system.xml"),
        "--board", "qemu_virt_riscv64",
        "--config", "debug",
        "--search-path", str(work),
        "-o", str(loader_img),
        "-r", str(report_txt),
    ], check=True)

    proc = subprocess.Popen(
        [
            "qemu-system-riscv64",
            "-machine", "virt", "-m", "2G",
            "-nographic", "-bios", "default",
            "-kernel", str(loader_img),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    passed = False
    try:
        assert proc.stdout is not None
        fd = proc.stdout.fileno()
        buf = ""
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            r, _, _ = select.select([fd], [], [], 0.25)
            if r:
                raw = os.read(fd, 4096)
                if not raw:
                    break
                text = raw.decode("utf-8", errors="replace")
                sys.stdout.write(text)
                sys.stdout.flush()
                buf += text
                if "SEL4_MICROKIT_PD_PASS" in buf:
                    passed = True
                    break
                if "SEL4_MICROKIT_PD_FAIL" in buf:
                    break
    finally:
        proc.kill()
        proc.wait(timeout=5)

    if not passed:
        print("[seL4-Microkit] FAIL", file=sys.stderr)
        return 1
    print("[seL4-Microkit] SEL4_MICROKIT_PD_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
