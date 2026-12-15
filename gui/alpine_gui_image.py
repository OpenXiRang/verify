#!/usr/bin/env python3
"""Build and cache a persistent Alpine Linux RISC-V64 ext4 disk image with X11, Wayland, Tcl/Tk, Qt6, WebKitGTK, and TUI tools."""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "os"))
from qemu_util import run_pty
from run_sys_caps import ensure_alpine_riscv64

CACHE_ROOT = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))

GUI_PACKAGES = [
    "python3", "py3-pillow",
    "ncurses", "dialog", "htop", "tmux", "vim",
    "xvfb", "xorg-server", "xf86-video-fbdev", "openbox", "xdpyinfo", "xdotool", "xwd", "scrot",
    "weston", "weston-backend-headless", "weston-backend-drm", "weston-shell-desktop", "weston-clients",
    "wayland-utils", "grim",
    "mesa-dri-gallium", "mesa-egl", "mesa-gles", "mesa-gl", "font-dejavu", "dbus",
    "tcl", "tk", "python3-tkinter",
    "qt6-qtbase", "qt6-qtwayland", "py3-qt6",
    "gtk+3.0", "gtk4.0", "webkit2gtk-4.1", "webkit2gtk-6.0", "py3-gobject3",
]


def ensure_initramfs_modules(alpine_cache: pathlib.Path) -> pathlib.Path:
    mods_dir = alpine_cache / "mods_tree"
    if (mods_dir / "modules").exists():
        return mods_dir / "modules"
    tar_uboot = sorted(alpine_cache.glob("alpine-uboot-*-riscv64.tar.gz"))[-1]
    initramfs = alpine_cache / "initramfs-lts"
    if not initramfs.exists():
        with tarfile.open(tar_uboot, "r:gz") as tf:
            for m in tf.getmembers():
                if m.name.endswith("initramfs-lts"):
                    with tf.extractfile(m) as src, open(initramfs, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    break
    assert initramfs.exists(), "Failed to extract initramfs-lts"
    if mods_dir.exists():
        shutil.rmtree(mods_dir)
    mods_dir.mkdir(parents=True)
    subprocess.run(
        ["sh", "-c", f"gzip -dc '{initramfs}' | cpio -id --quiet 'usr/lib/modules/*' 'lib/modules/*'"],
        cwd=mods_dir, check=True,
    )
    src_mods = mods_dir / "usr/lib/modules" if (mods_dir / "usr/lib/modules").exists() else mods_dir / "lib/modules"
    assert src_mods.exists(), "No modules in initramfs-lts"
    shutil.move(str(src_mods), str(mods_dir / "modules"))
    return mods_dir / "modules"


def build_boot_initrd(
    work: pathlib.Path,
    tar_root: pathlib.Path,
    mods_dir: pathlib.Path,
    payload_script: str,
    setup_net: bool = False,
) -> pathlib.Path:
    rootfs = work / "initrd_root"
    if rootfs.exists():
        shutil.rmtree(rootfs)
    rootfs.mkdir(parents=True)
    with tarfile.open(tar_root, "r:gz") as tf:
        tf.extractall(rootfs, filter="tar")
    shutil.copytree(mods_dir, rootfs / "lib/modules", dirs_exist_ok=True)
    shutil.copytree(mods_dir, rootfs / "usr/lib/modules", dirs_exist_ok=True)

    (rootfs / "xr_payload.sh").write_text(payload_script, encoding="utf-8")
    (rootfs / "xr_payload.sh").chmod(0o755)

    net_cmd = ""
    if setup_net:
        net_cmd = """
modprobe virtio_net 2>/dev/null || true
ip link set lo up
ip link set eth0 up
ip addr add 10.0.2.15/24 dev eth0
ip route add default via 10.0.2.2
mkdir -p /mnt/etc
echo "nameserver 10.0.2.3" > /mnt/etc/resolv.conf
"""

    init_script = f"""#!/bin/busybox sh
set -eu
trap '/bin/busybox poweroff -f' EXIT
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
/bin/busybox mkdir -p /dev/pts /dev/shm /run /tmp /mnt
/bin/busybox mount -t devpts devpts /dev/pts
/bin/busybox mount -t tmpfs tmpfs /tmp
/bin/busybox mount -t tmpfs tmpfs /run

modprobe virtio_pci 2>/dev/null || true
modprobe virtio_mmio 2>/dev/null || true
modprobe virtio_blk 2>/dev/null || true
modprobe virtio_gpu 2>/dev/null || true
modprobe ext4 2>/dev/null || true

i=0
while [ ! -b /dev/vda ] && [ "$i" -lt 30 ]; do
  sleep 0.2
  i=$((i + 1))
done
/bin/busybox mount -t ext4 /dev/vda /mnt
{net_cmd}
/bin/busybox mount --bind /proc /mnt/proc
/bin/busybox mount --bind /sys /mnt/sys
/bin/busybox mount --bind /dev /mnt/dev
/bin/busybox mount --bind /dev/pts /mnt/dev/pts
/bin/busybox mount --bind /run /mnt/run
/bin/busybox mkdir -p /mnt/tmp
/bin/busybox mount -t tmpfs tmpfs /mnt/tmp

cp /xr_payload.sh /mnt/tmp/xr_payload.sh
chmod +x /mnt/tmp/xr_payload.sh
chroot /mnt /bin/sh /tmp/xr_payload.sh

sync
umount /mnt/tmp 2>/dev/null || true
umount /mnt/run 2>/dev/null || true
umount /mnt/dev/pts 2>/dev/null || true
umount /mnt/dev 2>/dev/null || true
umount /mnt/sys 2>/dev/null || true
umount /mnt/proc 2>/dev/null || true
umount /mnt
echo "XR_GUEST_CLEAN_SHUTDOWN"
/bin/busybox poweroff -f
"""
    init_p = rootfs / "init"
    init_p.write_text(init_script, encoding="utf-8")
    init_p.chmod(0o755)

    initrd = work / "boot_initrd.cpio.gz"
    cpio_proc = subprocess.run(
        ["sh", "-c", "find . -print0 | cpio --null -ov --format=newc 2>/dev/null | gzip -1"],
        cwd=rootfs, capture_output=True, check=True,
    )
    initrd.write_bytes(cpio_proc.stdout)
    return initrd


def ensure_gui_rootfs() -> tuple[pathlib.Path, pathlib.Path, pathlib.Path, pathlib.Path]:
    alpine_cache = CACHE_ROOT / "alpine-riscv64"
    vmlinuz, tar_root = ensure_alpine_riscv64(alpine_cache)
    mods_dir = ensure_initramfs_modules(alpine_cache)

    gui_cache = CACHE_ROOT / "alpine-gui-rv64"
    gui_cache.mkdir(parents=True, exist_ok=True)
    ext4_img = gui_cache / "rootfs.ext4"
    ready_flag = gui_cache / ".ready_v1"
    if ext4_img.exists() and ready_flag.exists():
        return vmlinuz, tar_root, mods_dir, ext4_img

    work = ROOT / "build/gui_image_builder"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    stage = work / "stage"
    stage.mkdir()
    with tarfile.open(tar_root, "r:gz") as tf:
        tf.extractall(stage, filter="tar")
    shutil.copytree(mods_dir, stage / "lib/modules", dirs_exist_ok=True)
    shutil.copytree(mods_dir, stage / "usr/lib/modules", dirs_exist_ok=True)
    (stage / "etc/apk").mkdir(parents=True, exist_ok=True)
    (stage / "etc/apk/repositories").write_text(
        "https://dl-cdn.alpinelinux.org/alpine/latest-stable/main\n"
        "https://dl-cdn.alpinelinux.org/alpine/latest-stable/community\n",
        encoding="utf-8",
    )

    tmp_ext4 = gui_cache / "rootfs.ext4.building"
    if tmp_ext4.exists():
        tmp_ext4.unlink()
    subprocess.run(
        ["mke2fs", "-t", "ext4", "-d", str(stage), "-F", str(tmp_ext4), "3072M"],
        check=True, capture_output=True,
    )

    pkg_str = " ".join(GUI_PACKAGES)
    install_payload = f"""#!/bin/sh
set -eu
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
apk update
apk add --no-cache {pkg_str}
mkdir -p /run/dbus /tmp/.X11-unix /var/empty
dbus-uuidgen --ensure=/etc/machine-id
echo "ALPINE_GUI_APK_INSTALL_PASS"
"""
    # Build initrd pointing to tmp_ext4 as /dev/vda
    initrd = build_boot_initrd(work, tar_root, mods_dir, install_payload, setup_net=True)
    _, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-smp", "4", "-m", "1536M",
        "-nographic", "-bios", "default",
        "-kernel", str(vmlinuz), "-initrd", str(initrd),
        "-drive", f"if=virtio,format=raw,file={tmp_ext4}",
        "-netdev", "user,id=n0", "-device", "virtio-net-device,netdev=n0",
        "-append", "console=ttyS0 earlycon=sbi rdinit=/init panic=-1",
    ], timeout=600, idle_timeout=180)
    assert "ALPINE_GUI_APK_INSTALL_PASS" in out, f"GUI image build failed:\n{out[-1500:]}"
    assert "XR_GUEST_CLEAN_SHUTDOWN" in out, f"Unclean shutdown during GUI build:\n{out[-1000:]}"
    tmp_ext4.replace(ext4_img)
    ready_flag.write_text("v1\n", encoding="utf-8")
    shutil.rmtree(work, ignore_errors=True)
    return vmlinuz, tar_root, mods_dir, ext4_img


def make_overlay(work: pathlib.Path, base_ext4: pathlib.Path) -> pathlib.Path:
    overlay = work / "overlay.qcow2"
    subprocess.run([
        "qemu-img", "create", "-f", "qcow2", "-F", "raw", "-b", str(base_ext4), str(overlay),
    ], check=True, capture_output=True)
    return overlay


def run_gui_payload(
    name: str,
    payload_script: str,
    timeout: int = 240,
    mem: str = "1024M",
    virtio_gpu: bool = True,
) -> str:
    vmlinuz, tar_root, mods_dir, base_ext4 = ensure_gui_rootfs()
    work = ROOT / "build" / name
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    overlay = make_overlay(work, base_ext4)
    initrd = build_boot_initrd(work, tar_root, mods_dir, payload_script, setup_net=False)
    cmd = [
        "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-smp", "2", "-m", mem,
        "-nographic", "-bios", "default",
        "-kernel", str(vmlinuz), "-initrd", str(initrd),
        "-drive", f"if=virtio,format=qcow2,file={overlay}",
        "-append", "console=ttyS0 earlycon=sbi rdinit=/init panic=-1",
    ]
    if virtio_gpu:
        cmd.extend(["-device", "virtio-gpu-pci"])
    _, out = run_pty(cmd, timeout=timeout, idle_timeout=min(timeout, 150))
    return out


def main() -> int:
    vmlinuz, _, _, ext4_img = ensure_gui_rootfs()
    size_mb = ext4_img.stat().st_size / (1024 * 1024)
    print(f"[alpine_gui_image] ALPINE_GUI_ROOTFS_READY kernel={vmlinuz} disk={ext4_img} ({size_mb:.1f} MiB)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
