#!/usr/bin/env python3
"""Verify heterogeneous AMP co-execution: Big Linux (rv64) <-> Little FreeRTOS (rv32) over virtio-console/UART mailbox."""
import pathlib
import select
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "os"))
from qemu_util import run_pty
from run_sys_caps import ensure_alpine_initramfs_mods, ensure_alpine_riscv64

import importlib.util
_fr_spec = importlib.util.spec_from_file_location("run_freertos", str(ROOT / "rtos/run_freertos.py"))
_fr = importlib.util.module_from_spec(_fr_spec)
_fr_spec.loader.exec_module(_fr)


AMP_RT_MAIN = r"""#include <stdint.h>
#include "FreeRTOS.h"
#include "task.h"

#define UART_BASE   0x10000000UL
#define SYSCON_BASE 0x00100000UL

static void uart_puts(const char *s) {
    while (*s) {
        while ((*(volatile uint8_t *)(UART_BASE + 5) & 0x20) == 0) {}
        *(volatile uint8_t *)UART_BASE = (uint8_t)*s++;
    }
}

static int uart_getc_nonblock(void) {
    if (*(volatile uint8_t *)(UART_BASE + 5) & 0x01) {
        return (int)(*(volatile uint8_t *)UART_BASE);
    }
    return -1;
}

static void task_amp_rt(void *arg) {
    (void)arg;
    char buf[64];
    int idx = 0;
    uart_puts("AMP_RT_READY\n");
    for (;;) {
        int c = uart_getc_nonblock();
        if (c < 0) {
            vTaskDelay(1);
            continue;
        }
        if (c == '\r' || c == '\n') {
            buf[idx] = 0;
            if (idx > 0) {
                if (buf[0] == 'A' && buf[4] == 'P') {
                    uart_puts("AMP_PONG 105\n");
                } else if (buf[0] == 'A' && buf[4] == 'D') {
                    uart_puts("AMP_RT_BYE\n");
                    *(volatile uint32_t *)SYSCON_BASE = 0x5555U;
                    while (1) {}
                }
            }
            idx = 0;
        } else if (idx < 62) {
            buf[idx++] = (char)c;
        }
    }
}

void vApplicationMallocFailedHook(void) {}
void vApplicationStackOverflowHook(TaskHandle_t t, char *n) { (void)t; (void)n; }

int main(void) {
    xTaskCreate(task_amp_rt, "amp_rt", 512, NULL, 2, NULL);
    vTaskStartScheduler();
    return 0;
}
"""


def build_freertos_elf(work: pathlib.Path, main_c: str, out_name: str) -> pathlib.Path:
    cache = pathlib.Path("/tmp/os-cache/FreeRTOS-Kernel")
    if not (cache / ".git").exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--depth=1", "https://github.com/FreeRTOS/FreeRTOS-Kernel.git", str(cache)], check=True)

    bdir = work / f"rt_build_{out_name}"
    bdir.mkdir(parents=True, exist_ok=True)
    (bdir / "FreeRTOSConfig.h").write_text(_fr.FREERTOS_CFG, encoding="utf-8")
    (bdir / "stdlib.h").write_text(_fr.MINI_STDLIB_H, encoding="utf-8")
    (bdir / "string.h").write_text(_fr.MINI_STRING_H, encoding="utf-8")
    (bdir / "mini_libc.c").write_text(_fr.MINI_LIBC_C, encoding="utf-8")
    (bdir / "link.ld").write_text(_fr.FREERTOS_LD, encoding="utf-8")
    (bdir / "start.S").write_text(_fr.FREERTOS_START, encoding="utf-8")
    (bdir / "main.c").write_text(main_c, encoding="utf-8")

    port = cache / "portable/GCC/RISC-V"
    srcs = [
        str(bdir / "start.S"),
        str(bdir / "mini_libc.c"),
        str(bdir / "main.c"),
        str(cache / "tasks.c"),
        str(cache / "queue.c"),
        str(cache / "list.c"),
        str(cache / "timers.c"),
        str(cache / "portable/MemMang/heap_4.c"),
        str(port / "port.c"),
        str(port / "portASM.S"),
    ]
    elf = bdir / out_name
    cc = "riscv64-unknown-elf-gcc" if shutil.which("riscv64-unknown-elf-gcc") else "riscv64-linux-gnu-gcc"
    inc_dir = subprocess.check_output([cc, "-print-file-name=include"]).decode().strip()
    subprocess.run([
        cc,
        "-march=rv32imac_zicsr", "-mabi=ilp32", "-mcmodel=medany",
        "-Os", "-ffreestanding", "-nostdlib", "-nostdinc",
        f"-isystem{inc_dir}",
        f"-I{bdir}", f"-I{cache / 'include'}", f"-I{port}",
        f"-I{port / 'chip_specific_extensions/RV32I_CLINT_no_extensions'}",
        "-DportasmHANDLE_INTERRUPT=0",
        f"-T{bdir / 'link.ld'}",
        *srcs, "-lgcc", "-o", str(elf),
    ], check=True)
    return elf


def connect_unix(path: pathlib.Path, timeout: float = 20.0) -> socket.socket:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if path.exists():
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(str(path))
                s.setblocking(False)
                return s
            except OSError:
                pass
        time.sleep(0.05)
    raise TimeoutError(f"Timeout connecting to {path}")


def main() -> int:
    vmlinuz, tar_root = ensure_alpine_riscv64(pathlib.Path("/tmp/os-cache/alpine-riscv64"))
    mods_dir = ensure_alpine_initramfs_mods(pathlib.Path("/tmp/os-cache/alpine-riscv64"))

    work = ROOT / "build/topo_amp"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    rt_elf = build_freertos_elf(work, AMP_RT_MAIN, "rt_amp.elf")

    rootfs = work / "rootfs"
    rootfs.mkdir()
    with tarfile.open(tar_root, "r:gz") as tf:
        tf.extractall(rootfs, filter="tar")
    xr_mods = rootfs / "usr/lib/xr_mods"
    xr_mods.mkdir(parents=True, exist_ok=True)
    for ko in ("virtio_ring.ko", "virtio.ko", "virtio_mmio.ko", "virtio_console.ko"):
        matches = list(mods_dir.rglob(ko))
        assert matches, f"Missing {ko}"
        shutil.copy2(matches[0], xr_mods / ko)

    init_script = """#!/bin/busybox sh
set -eu
trap '/bin/busybox poweroff -f' EXIT
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
/bin/busybox mount -t tmpfs tmpfs /tmp

for m in virtio_ring.ko virtio.ko virtio_mmio.ko virtio_console.ko; do
  insmod "/usr/lib/xr_mods/$m"
done
i=0
while [ ! -c /dev/hvc0 ] && [ "$i" -lt 30 ]; do
  sleep 0.1
  i=$((i + 1))
done
stty -F /dev/hvc0 raw -echo 2>/dev/null || true
cat /dev/hvc0 > /tmp/amp_rx.log &
RX_PID=$!

sleep 0.5
printf "AMP_PING 10\\n" > /dev/hvc0
j=0
while [ "$j" -lt 40 ]; do
  if grep -q "AMP_PONG 105" /tmp/amp_rx.log 2>/dev/null; then
    break
  fi
  sleep 0.25
  j=$((j + 1))
done
cat /tmp/amp_rx.log || true
grep -q "AMP_PONG 105" /tmp/amp_rx.log
printf "AMP_DONE\\n" > /dev/hvc0
echo "AMP_LINUX_RTOS_COOP_PASS"
kill "$RX_PID" 2>/dev/null || true
/bin/busybox poweroff -f
"""
    init_p = rootfs / "init"
    init_p.write_text(init_script, encoding="utf-8")
    init_p.chmod(0o755)

    initrd = work / "initrd.cpio.gz"
    cpio_proc = subprocess.run(
        ["sh", "-c", "find . -print0 | cpio --null -ov --format=newc 2>/dev/null | gzip -1"],
        cwd=rootfs, capture_output=True, check=True,
    )
    initrd.write_bytes(cpio_proc.stdout)

    rt_sock_p = work / "rt_uart.sock"
    big_sock_p = work / "big_hvc.sock"

    rt_proc = subprocess.Popen([
        "qemu-system-riscv32", "-M", "virt", "-m", "32M",
        "-nographic", "-bios", "none", "-kernel", str(rt_elf),
        "-serial", f"unix:{rt_sock_p},server=on,wait=off",
    ], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    stop_relay = threading.Event()

    def relay() -> None:
        s_rt = connect_unix(rt_sock_p)
        s_big = connect_unix(big_sock_p)
        try:
            while not stop_relay.is_set():
                rlist, _, _ = select.select([s_rt, s_big], [], [], 0.05)
                for s in rlist:
                    try:
                        data = s.recv(4096)
                    except BlockingIOError:
                        continue
                    except OSError:
                        return
                    if not data:
                        return
                    dst = s_big if s is s_rt else s_rt
                    try:
                        dst.sendall(data)
                    except OSError:
                        return
        finally:
            s_rt.close()
            s_big.close()

    try:
        relay_t = threading.Thread(target=relay, daemon=True)
        relay_t.start()
        _, out = run_pty([
            "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-smp", "1", "-m", "256M",
            "-nographic", "-bios", "default",
            "-chardev", f"socket,id=amp0,path={big_sock_p},server=on,wait=off",
            "-device", "virtio-serial-device", "-device", "virtconsole,chardev=amp0",
            "-kernel", str(vmlinuz), "-initrd", str(initrd),
            "-append", "console=ttyS0 earlycon=sbi rdinit=/init panic=-1",
        ], timeout=120)
        assert "AMP_LINUX_RTOS_COOP_PASS" in out, f"AMP co-exec failed:\n{out}"
        try:
            rt_proc.wait(timeout=15)
            assert rt_proc.returncode == 0, f"RT core exited {rt_proc.returncode}"
        except subprocess.TimeoutExpired:
            rt_proc.terminate()
            rt_proc.wait(timeout=5)
    finally:
        stop_relay.set()
        if rt_proc.poll() is None:
            rt_proc.terminate()
            rt_proc.wait(timeout=5)

    print("[topo_amp] AMP_LINUX_RTOS_COOP_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
