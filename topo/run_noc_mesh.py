#!/usr/bin/env python3
"""Verify 4-node heterogeneous 2x2 XY-routed Mesh NoC: Control Linux + Worker Linux + FreeRTOS RT + Bare-metal Compute."""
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
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from mesh_router import Mesh2x2Router
from qemu_util import run_pty
from run_amp_matrix import build_freertos_elf, connect_unix
from run_sys_caps import ensure_alpine_initramfs_mods, ensure_alpine_riscv64


NOC_RTOS_MAIN = r"""#include <stdint.h>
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

static int contains(const char *hay, const char *ndl) {
    for (int i = 0; hay[i]; i++) {
        int j = 0;
        while (ndl[j] && hay[i + j] == ndl[j]) j++;
        if (!ndl[j]) return 1;
    }
    return 0;
}

static void task_noc_rt(void *arg) {
    (void)arg;
    char buf[96];
    int idx = 0;
    for (;;) {
        int c = uart_getc_nonblock();
        if (c < 0) {
            vTaskDelay(1);
            continue;
        }
        if (c == '\r' || c == '\n') {
            buf[idx] = 0;
            if (idx > 0) {
                if (contains(buf, "JOB_RTOS")) {
                    uart_puts("TX 0 0 RTOS_OK_77\n");
                } else if (contains(buf, "DONE")) {
                    *(volatile uint32_t *)SYSCON_BASE = 0x5555U;
                    while (1) {}
                }
            }
            idx = 0;
        } else if (idx < 94) {
            buf[idx++] = (char)c;
        }
    }
}

void vApplicationMallocFailedHook(void) {}
void vApplicationStackOverflowHook(TaskHandle_t t, char *n) { (void)t; (void)n; }

int main(void) {
    xTaskCreate(task_noc_rt, "noc_rt", 512, NULL, 2, NULL);
    vTaskStartScheduler();
    return 0;
}
"""

BARE_START_S = r""".section .text.init
.globl _start
_start:
  la sp, _stack_top
  la t0, __bss_start
  la t1, __bss_end
1:
  bge t0, t1, 2f
  sw zero, 0(t0)
  addi t0, t0, 4
  j 1b
2:
  call main
3:
  wfi
  j 3b
"""

BARE_LD = r"""OUTPUT_ARCH("riscv")
ENTRY(_start)
SECTIONS {
  . = 0x80000000;
  .text : { *(.text.init) *(.text*) }
  .rodata : { *(.rodata*) }
  .data : { *(.data*) }
  .bss : { __bss_start = .; *(.bss*) *(COMMON) __bss_end = .; }
  _stack_top = . + 0x4000;
}
"""

BARE_MAIN_C = r"""#include <stdint.h>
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

static int contains(const char *hay, const char *ndl) {
    for (int i = 0; hay[i]; i++) {
        int j = 0;
        while (ndl[j] && hay[i + j] == ndl[j]) j++;
        if (!ndl[j]) return 1;
    }
    return 0;
}

int main(void) {
    char buf[96];
    int idx = 0;
    for (;;) {
        int c = uart_getc_nonblock();
        if (c < 0) continue;
        if (c == '\r' || c == '\n') {
            buf[idx] = 0;
            if (idx > 0) {
                if (contains(buf, "JOB_BARE")) {
                    uart_puts("TX 0 0 BARE_OK_99\n");
                } else if (contains(buf, "DONE")) {
                    *(volatile uint32_t *)SYSCON_BASE = 0x5555U;
                    while (1) {}
                }
            }
            idx = 0;
        } else if (idx < 94) {
            buf[idx++] = (char)c;
        }
    }
}
"""


def build_bare_elf(work: pathlib.Path) -> pathlib.Path:
    bdir = work / "bare_build"
    bdir.mkdir(parents=True, exist_ok=True)
    (bdir / "start.S").write_text(BARE_START_S, encoding="utf-8")
    (bdir / "link.ld").write_text(BARE_LD, encoding="utf-8")
    (bdir / "main.c").write_text(BARE_MAIN_C, encoding="utf-8")
    elf = bdir / "bare_compute.elf"
    subprocess.run([
        "riscv64-linux-gnu-gcc",
        "-march=rv32imac_zicsr", "-mabi=ilp32", "-mcmodel=medany",
        "-Os", "-ffreestanding", "-nostdlib",
        f"-T{bdir / 'link.ld'}",
        str(bdir / "start.S"), str(bdir / "main.c"), "-lgcc", "-o", str(elf),
    ], check=True)
    return elf


def build_linux_initrd(work: pathlib.Path, name: str, tar_root: pathlib.Path, mods_dir: pathlib.Path, init_script: str) -> pathlib.Path:
    rootfs = work / f"rootfs_{name}"
    rootfs.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_root, "r:gz") as tf:
        tf.extractall(rootfs, filter="tar")
    xr_mods = rootfs / "usr/lib/xr_mods"
    xr_mods.mkdir(parents=True, exist_ok=True)
    for ko in ("virtio_ring.ko", "virtio.ko", "virtio_mmio.ko", "virtio_console.ko"):
        matches = list(mods_dir.rglob(ko))
        assert matches, f"Missing {ko}"
        shutil.copy2(matches[0], xr_mods / ko)
    init_p = rootfs / "init"
    init_p.write_text(init_script, encoding="utf-8")
    init_p.chmod(0o755)
    initrd = work / f"initrd_{name}.cpio.gz"
    cpio_proc = subprocess.run(
        ["sh", "-c", "find . -print0 | cpio --null -ov --format=newc 2>/dev/null | gzip -1"],
        cwd=rootfs, capture_output=True, check=True,
    )
    initrd.write_bytes(cpio_proc.stdout)
    return initrd


def main() -> int:
    cache = pathlib.Path("/tmp/os-cache/alpine-riscv64")
    vmlinuz, tar_root = ensure_alpine_riscv64(cache)
    mods_dir = ensure_alpine_initramfs_mods(cache)

    work = ROOT / "build/topo_noc"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    rt_elf = build_freertos_elf(work, NOC_RTOS_MAIN, "noc_rt.elf")
    bare_elf = build_bare_elf(work)

    ctrl_init = """#!/bin/busybox sh
set -eu
trap '/bin/busybox poweroff -f' EXIT
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
/bin/busybox mount -t tmpfs tmpfs /tmp
for m in virtio_ring.ko virtio.ko virtio_mmio.ko virtio_console.ko; do insmod "/usr/lib/xr_mods/$m"; done
i=0; while [ ! -c /dev/hvc0 ] && [ "$i" -lt 30 ]; do sleep 0.1; i=$((i+1)); done
stty -F /dev/hvc0 raw -echo 2>/dev/null || true
cat /dev/hvc0 > /tmp/mesh_rx.log &
RX_PID=$!

# Retry sending until all 3 heterogeneous nodes reply across 2x2 XY mesh
j=0
while [ "$j" -lt 60 ]; do
  grep -q "WORKER_OK_42" /tmp/mesh_rx.log 2>/dev/null || printf "TX 0 1 JOB_WORKER\\n" > /dev/hvc0
  grep -q "RTOS_OK_77" /tmp/mesh_rx.log 2>/dev/null || printf "TX 1 0 JOB_RTOS\\n" > /dev/hvc0
  grep -q "BARE_OK_99" /tmp/mesh_rx.log 2>/dev/null || printf "TX 1 1 JOB_BARE\\n" > /dev/hvc0
  if grep -q "WORKER_OK_42" /tmp/mesh_rx.log 2>/dev/null && \
     grep -q "RTOS_OK_77" /tmp/mesh_rx.log 2>/dev/null && \
     grep -q "BARE_OK_99" /tmp/mesh_rx.log 2>/dev/null; then
    break
  fi
  sleep 0.5
  j=$((j + 1))
done
cat /tmp/mesh_rx.log || true
grep -q "WORKER_OK_42" /tmp/mesh_rx.log
grep -q "RTOS_OK_77" /tmp/mesh_rx.log
grep -q "BARE_OK_99" /tmp/mesh_rx.log

printf "TX 0 1 DONE\\n" > /dev/hvc0
printf "TX 1 0 DONE\\n" > /dev/hvc0
printf "TX 1 1 DONE\\n" > /dev/hvc0
echo "NOC_2X2_MESH_4NODE_PASS"
kill "$RX_PID" 2>/dev/null || true
/bin/busybox poweroff -f
"""

    worker_init = """#!/bin/busybox sh
set -eu
trap '/bin/busybox poweroff -f' EXIT
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
/bin/busybox mount -t tmpfs tmpfs /tmp
for m in virtio_ring.ko virtio.ko virtio_mmio.ko virtio_console.ko; do insmod "/usr/lib/xr_mods/$m"; done
i=0; while [ ! -c /dev/hvc0 ] && [ "$i" -lt 30 ]; do sleep 0.1; i=$((i+1)); done
stty -F /dev/hvc0 raw -echo 2>/dev/null || true
while IFS= read -r line; do
  case "$line" in
    *JOB_WORKER*) printf "TX 0 0 WORKER_OK_42\\n" > /dev/hvc0 ;;
    *DONE*) break ;;
  esac
done < /dev/hvc0
/bin/busybox poweroff -f
"""

    ctrl_initrd = build_linux_initrd(work, "ctrl", tar_root, mods_dir, ctrl_init)
    worker_initrd = build_linux_initrd(work, "worker", tar_root, mods_dir, worker_init)

    router = Mesh2x2Router()
    socks = {
        (0, 0): work / "n00.sock",
        (0, 1): work / "n01.sock",
        (1, 0): work / "n10.sock",
        (1, 1): work / "n11.sock",
    }

    procs: list[subprocess.Popen] = []
    # Node(0,1) Worker Linux, Node(1,0) FreeRTOS RT, Node(1,1) Bare-metal Compute
    procs.append(subprocess.Popen([
        "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-smp", "1", "-m", "192M",
        "-nographic", "-bios", "default",
        "-chardev", f"socket,id=m01,path={socks[(0, 1)]},server=on,wait=off",
        "-device", "virtio-serial-device", "-device", "virtconsole,chardev=m01",
        "-kernel", str(vmlinuz), "-initrd", str(worker_initrd),
        "-append", "console=ttyS0 earlycon=sbi rdinit=/init panic=-1",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    procs.append(subprocess.Popen([
        "qemu-system-riscv32", "-M", "virt", "-m", "32M",
        "-nographic", "-bios", "none", "-kernel", str(rt_elf),
        "-serial", f"unix:{socks[(1, 0)]},server=on,wait=off",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    procs.append(subprocess.Popen([
        "qemu-system-riscv32", "-M", "virt", "-m", "32M",
        "-nographic", "-bios", "none", "-kernel", str(bare_elf),
        "-serial", f"unix:{socks[(1, 1)]},server=on,wait=off",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

    stop_mesh = threading.Event()

    def node_bridge(coord: tuple[int, int]) -> None:
        s = connect_unix(socks[coord], timeout=30.0)
        buf = b""
        def rx_pump() -> None:
            while not stop_mesh.is_set():
                pkt = router.recv(coord, timeout=0.2)
                if pkt is not None:
                    sx, sy = pkt["src"]
                    hops = "->".join(f"({hx},{hy})" for hx, hy in pkt["hops"])
                    msg = f"RX {sx} {sy} {hops} {pkt['payload']}\n".encode("utf-8")
                    try:
                        s.sendall(msg)
                    except OSError:
                        return
        rt_t = threading.Thread(target=rx_pump, daemon=True)
        rt_t.start()
        try:
            while not stop_mesh.is_set():
                rlist, _, _ = select.select([s], [], [], 0.1)
                if not rlist:
                    continue
                try:
                    data = s.recv(4096)
                except BlockingIOError:
                    continue
                except OSError:
                    break
                if not data:
                    break
                buf += data
                while b"\n" in buf:
                    raw_line, buf = buf.split(b"\n", 1)
                    line = raw_line.decode("utf-8", errors="ignore").strip()
                    if line.startswith("TX "):
                        parts = line.split(" ", 3)
                        if len(parts) == 4:
                            dx, dy, payload = int(parts[1]), int(parts[2]), parts[3]
                            if (dx, dy) in socks:
                                router.send(coord, (dx, dy), payload)
        finally:
            s.close()

    for coord in socks:
        threading.Thread(target=node_bridge, args=(coord,), daemon=True).start()

    try:
        _, out = run_pty([
            "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-smp", "1", "-m", "192M",
            "-nographic", "-bios", "default",
            "-chardev", f"socket,id=m00,path={socks[(0, 0)]},server=on,wait=off",
            "-device", "virtio-serial-device", "-device", "virtconsole,chardev=m00",
            "-kernel", str(vmlinuz), "-initrd", str(ctrl_initrd),
            "-append", "console=ttyS0 earlycon=sbi rdinit=/init panic=-1",
        ], timeout=150)
        assert "NOC_2X2_MESH_4NODE_PASS" in out, f"NoC mesh failed:\n{out}"
        for p in procs:
            p.wait(timeout=20)
            assert p.returncode == 0, f"Mesh node exited {p.returncode}"
    finally:
        stop_mesh.set()
        for p in procs:
            if p.poll() is None:
                p.terminate()
                p.wait(timeout=5)

    assert router.routed_count >= 6, f"Expected >=6 routed packets, got {router.routed_count}"
    assert router.max_hops >= 2, f"Expected multi-hop XY route (max_hops>=2), got {router.max_hops}"
    print(f"[topo_noc] NOC_2X2_MESH_4NODE_PASS routed={router.routed_count} total_hops={router.total_hops} max_hops={router.max_hops}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
