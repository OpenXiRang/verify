#!/usr/bin/env python3
"""Verify seL4 Microkit SDK 2.4.0 (BSD-2-Clause, LionsOS/sDDF architecture) on qemu-system-riscv64:
4 isolated Protection Domains: uart_drv_pd (MMIO+IRQ10) <-> mux_pd <-> app_pd + mon_pd watchdog.
"""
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
    <memory_region name="uart_mmio" size="0x1000" phys_addr="0x10000000" />
    <memory_region name="drv_mux_ring" size="0x1000" />
    <memory_region name="mux_app_ring" size="0x1000" />

    <protection_domain name="mon_pd" priority="254">
        <program_image path="mon_pd.elf" />
    </protection_domain>

    <protection_domain name="uart_drv_pd" priority="250">
        <program_image path="uart_drv_pd.elf" />
        <map mr="uart_mmio" vaddr="0x5_000_000" perms="rw" cached="false" setvar_vaddr="uart_base" />
        <map mr="drv_mux_ring" vaddr="0x4_000_000" perms="rw" setvar_vaddr="drv_ring_base" />
        <irq irq="10" id="2" />
    </protection_domain>

    <protection_domain name="mux_pd" priority="200">
        <program_image path="mux_pd.elf" />
        <map mr="drv_mux_ring" vaddr="0x4_000_000" perms="rw" setvar_vaddr="drv_ring_base" />
        <map mr="mux_app_ring" vaddr="0x4_001_000" perms="rw" setvar_vaddr="app_ring_base" />
    </protection_domain>

    <protection_domain name="app_pd" priority="150">
        <program_image path="app_pd.elf" />
        <map mr="mux_app_ring" vaddr="0x4_001_000" perms="rw" setvar_vaddr="app_ring_base" />
    </protection_domain>

    <!-- sDDF data path: app_pd <-> mux_pd <-> uart_drv_pd (zero direct share between app_pd and uart_drv_pd) -->
    <channel>
        <end pd="uart_drv_pd" id="1" />
        <end pd="mux_pd" id="1" />
    </channel>
    <channel>
        <end pd="mux_pd" id="2" />
        <end pd="app_pd" id="1" />
    </channel>

    <!-- Watchdog health heartbeats -> mon_pd -->
    <channel>
        <end pd="uart_drv_pd" id="3" />
        <end pd="mon_pd" id="1" />
    </channel>
    <channel>
        <end pd="mux_pd" id="3" />
        <end pd="mon_pd" id="2" />
    </channel>
    <channel>
        <end pd="app_pd" id="3" />
        <end pd="mon_pd" id="3" />
    </channel>
</system>
"""

UART_DRV_C = r"""
#include <stdint.h>
#include <microkit.h>

volatile uintptr_t uart_base;
volatile uintptr_t drv_ring_base;

static uint32_t irq_seen = 0;
static uint32_t frames_done = 0;
static uint32_t hb_sent = 0;

static inline uint32_t mix32(uint32_t x) {
    x ^= 0xA5A55A5AU;
    x = (x << 7) | (x >> 25);
    return x + 0x13579BDFU;
}

static void maybe_heartbeat(void) {
    if (!hb_sent && irq_seen >= 1 && frames_done >= 4) {
        hb_sent = 1;
        microkit_dbg_puts("[microkit] uart_drv_pd irq+4frames ok\n");
        microkit_notify(3);
    }
}

void init(void) {
    volatile uint8_t *uart = (volatile uint8_t *)uart_base;
    /* Trigger a real QEMU 16550A THRE interrupt on PLIC IRQ 10 */
    uart[1] = 0x02; /* IER: Enable THRE */
    uart[0] = 'S';
    microkit_dbg_puts("[microkit] uart_drv_pd armed IRQ10\n");
}

void notified(microkit_channel ch) {
    if (ch == 2) {
        volatile uint8_t *uart = (volatile uint8_t *)uart_base;
        (void)uart[2]; /* read IIR */
        uart[1] = 0x00; /* disable THRE after verifying delivery */
        irq_seen++;
        microkit_irq_ack(2);
        microkit_dbg_puts("[microkit] uart_drv_pd PLIC IRQ10 handled\n");
        maybe_heartbeat();
    } else if (ch == 1) {
        volatile uint32_t *ring = (volatile uint32_t *)drv_ring_base;
        uint32_t seq = ring[0];
        uint32_t payload = ring[1];
        ring[2] = seq;
        ring[3] = mix32(payload ^ seq);
        frames_done++;
        microkit_notify(1);
        maybe_heartbeat();
    }
}
"""

MUX_C = r"""
#include <stdint.h>
#include <microkit.h>

volatile uintptr_t drv_ring_base;
volatile uintptr_t app_ring_base;

static uint32_t routed = 0;

void init(void) {
    microkit_dbg_puts("[microkit] mux_pd ready\n");
}

void notified(microkit_channel ch) {
    volatile uint32_t *drv = (volatile uint32_t *)drv_ring_base;
    volatile uint32_t *app = (volatile uint32_t *)app_ring_base;
    if (ch == 2) {
        /* App -> Mux -> Driver */
        uint32_t seq = app[0];
        uint32_t payload = app[1];
        drv[0] = seq;
        drv[1] = payload;
        microkit_notify(1);
    } else if (ch == 1) {
        /* Driver -> Mux -> App */
        app[2] = drv[2];
        app[3] = drv[3];
        routed++;
        microkit_notify(2);
        if (routed == 4) {
            microkit_dbg_puts("[microkit] mux_pd routed 4 frames\n");
            microkit_notify(3);
        }
    }
}
"""

APP_C = r"""
#include <stdint.h>
#include <microkit.h>

volatile uintptr_t app_ring_base;

static const uint32_t kPayloads[4] = {
    0x5E14CAFEU, 0x20261231U, 0xDEADC0DEU, 0x01234567U
};
static uint32_t cur_seq = 0;

static inline uint32_t expect_mix(uint32_t x) {
    x ^= 0xA5A55A5AU;
    x = (x << 7) | (x >> 25);
    return x + 0x13579BDFU;
}

static void send_next(void) {
    volatile uint32_t *app = (volatile uint32_t *)app_ring_base;
    app[0] = cur_seq + 1U;
    app[1] = kPayloads[cur_seq];
    app[2] = 0;
    app[3] = 0;
    microkit_notify(1);
}

void init(void) {
    cur_seq = 0;
    send_next();
}

void notified(microkit_channel ch) {
    if (ch == 1) {
        volatile uint32_t *app = (volatile uint32_t *)app_ring_base;
        uint32_t exp_seq = cur_seq + 1U;
        uint32_t exp_val = expect_mix(kPayloads[cur_seq] ^ exp_seq);
        if (app[2] != exp_seq || app[3] != exp_val) {
            microkit_dbg_puts("SEL4_MICROKIT_PD_FAIL\n");
            return;
        }
        cur_seq++;
        if (cur_seq < 4) {
            send_next();
        } else {
            microkit_dbg_puts("[microkit] app_pd 4/4 roundtrip verified\n");
            microkit_notify(3);
        }
    }
}
"""

MON_C = r"""
#include <stdint.h>
#include <microkit.h>

static uint32_t hb_mask = 0;

void init(void) {
    microkit_dbg_puts("[microkit] mon_pd watchdog ready\n");
}

void notified(microkit_channel ch) {
    if (ch >= 1 && ch <= 3) {
        hb_mask |= (1U << (ch - 1U));
        if (hb_mask == 0x7U) {
            microkit_dbg_puts("SEL4_MICROKIT_4PD_SDDF_DRIVER_MUX_APP_PASS\n");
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
    sources = {
        "uart_drv_pd": UART_DRV_C,
        "mux_pd": MUX_C,
        "app_pd": APP_C,
        "mon_pd": MON_C,
    }
    cflags = [
        "riscv64-unknown-elf-gcc",
        "-march=rv64imafdc_zicsr", "-mabi=lp64d",
        "-O2", "-ffreestanding", "-nostdlib", "-fno-pic", "-fno-pie",
        "-mcmodel=medany",
        f"-I{inc_dir}",
    ]
    for name, src in sources.items():
        c_file = work / f"{name}.c"
        obj = work / f"{name}.o"
        elf = work / f"{name}.elf"
        c_file.write_text(src, encoding="utf-8", newline="\n")
        subprocess.run(cflags + ["-c", str(c_file), "-o", str(obj)], check=True)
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
                if "SEL4_MICROKIT_4PD_SDDF_DRIVER_MUX_APP_PASS" in buf:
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
    print("[seL4-Microkit] SEL4_MICROKIT_4PD_SDDF_DRIVER_MUX_APP_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
