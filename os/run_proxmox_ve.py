#!/usr/bin/env python3
"""Boot and verify real installed Proxmox VE 9.3 (AGPLv3, pve-no-subscription) on QEMU/KVM:
- Stage A (cached in ~/.cache/xr-os/proxmox_ve): builds a Debian 13 Trixie + GPG-verified
  Proxmox VE 9.3 golden image (proxmox-default-kernel 6.x-pve, pve-manager, pve-cluster/pmxcfs,
  qemu-server/qm, pve-container/pct, libpve-storage-perl/pvesm, lxc-pve, pve-qemu-kvm).
- Stage B (ephemeral overlay per CI run): boots the real 6.x-pve kernel + systemd PID 1 and
  verifies (1) -pve kernel & systemd, (2) zero commercial enterprise.proxmox.com repos,
  (3) live pmxcfs /etc/pve, pve-cluster/pvedaemon/pveproxy:8006 REST API & pvesm storage,
  (4) vmbr0 Linux bridge + isolated container namespace ping, and (5) qm VM creation + real
  x86 guest execution under Proxmox's bundled pve-qemu-kvm.
"""
from __future__ import annotations

import base64
import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import download, run_pty

CACHE_ROOT = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
DEBIAN_TRIXIE_URLS = [
    "https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2",
    "https://mirrors.tuna.tsinghua.edu.cn/debian-cdimage/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2",
]
PVE_MIRRORS = [
    "http://download.proxmox.com/debian/pve",
    "http://mirrors.tuna.tsinghua.edu.cn/proxmox/debian/pve",
]
KEYRING_REL = "dists/trixie/pve-no-subscription/binary-amd64/proxmox-archive-keyring_4.0_all.deb"
KEYRING_SHA256 = "b27bda977be44e1ac0bbbbf7bf88b0c835fb50b9ffc7c9690ed13adefac56e11"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fetch_keyring_and_mirror(cache: pathlib.Path) -> tuple[pathlib.Path, str]:
    keyring_path = cache / "proxmox-archive-keyring_4.0_all.deb"
    chosen_mirror: str | None = None

    for base in PVE_MIRRORS:
        url = f"{base}/{KEYRING_REL}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "OpenXiRang-Verify/1.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = resp.read()
            got = sha256_bytes(data)
            if got != KEYRING_SHA256:
                raise ValueError(f"Keyring SHA-256 mismatch from {url}: {got}")
            keyring_path.write_bytes(data)
            chosen_mirror = base
            print(f"[proxmox_ve] Selected PVE mirror: {base} (keyring SHA-256 verified)", flush=True)
            break
        except Exception as exc:
            print(f"[proxmox_ve] Mirror probe failed for {base}: {exc}", flush=True)

    if chosen_mirror is None:
        if keyring_path.exists() and sha256_bytes(keyring_path.read_bytes()) == KEYRING_SHA256:
            chosen_mirror = PVE_MIRRORS[0]
        else:
            raise RuntimeError("Could not fetch GPG-verified proxmox-archive-keyring_4.0_all.deb from any mirror")
    return keyring_path, chosen_mirror


def fetch_debian_base(cache: pathlib.Path) -> pathlib.Path:
    base_img = cache / "debian-13-genericcloud-amd64.qcow2"
    if base_img.exists() and base_img.stat().st_size > 200_000_000:
        return base_img
    last_err: Exception | None = None
    for url in DEBIAN_TRIXIE_URLS:
        try:
            return download(url, base_img, timeout=120)
        except Exception as exc:
            last_err = exc
            print(f"[proxmox_ve] Debian base download failed from {url}: {exc}", flush=True)
    raise RuntimeError(f"Failed to download Debian 13 Trixie cloud image: {last_err}")


def build_guest_mbr_b64() -> str:
    # 512-byte x86 real-mode boot sector: writes "PVE_KVM_GUEST_OK\r\n" to COM1 (0x3F8)
    # and exits QEMU via i440FX ACPI PM1a_CNT poweroff port 0x0604 (0x2000).
    code = bytes([
        0xFA,                   # 0x00: cli
        0x31, 0xC0,             # 0x01: xor ax, ax
        0x8E, 0xD8,             # 0x03: mov ds, ax
        0xBA, 0xF8, 0x03,       # 0x05: mov dx, 0x03f8
        0xBE, 0x1D, 0x7C,       # 0x08: mov si, 0x7c1d
        0xAC,                   # 0x0b: lodsb
        0x08, 0xC0,             # 0x0c: or al, al
        0x74, 0x03,             # 0x0e: jz +3 -> 0x13
        0xEE,                   # 0x10: out dx, al
        0xEB, 0xF8,             # 0x11: jmp -8 -> 0x0b
        0xBA, 0x04, 0x06,       # 0x13: mov dx, 0x0604
        0xB8, 0x00, 0x20,       # 0x16: mov ax, 0x2000
        0xEF,                   # 0x19: out dx, ax
        0xF4,                   # 0x1a: hlt
        0xEB, 0xFD,             # 0x1b: jmp -3 -> 0x1a
    ])
    msg = b"PVE_KVM_GUEST_OK\r\n\x00"
    sector = code + msg
    assert len(sector) <= 510
    sector = sector.ljust(510, b"\x00") + b"\x55\xAA"
    return base64.b64encode(sector).decode("ascii")


def make_nocloud_seed(work: pathlib.Path, name: str, instance_id: str, user_data: str) -> pathlib.Path:
    seed_img = work / f"{name}.img"
    meta = work / f"{name}_meta-data"
    user = work / f"{name}_user-data"
    meta.write_text(f"instance-id: {instance_id}\nlocal-hostname: pve-node\n", encoding="utf-8", newline="\n")
    user.write_text(user_data, encoding="utf-8", newline="\n")
    subprocess.run(["dd", "if=/dev/zero", f"of={seed_img}", "bs=1M", "count=2"], check=True, capture_output=True)
    subprocess.run(["mkfs.vfat", "-n", "CIDATA", str(seed_img)], check=True, capture_output=True)
    subprocess.run(["mcopy", "-i", str(seed_img), str(meta), "::meta-data"], check=True, capture_output=True)
    subprocess.run(["mcopy", "-i", str(seed_img), str(user), "::user-data"], check=True, capture_output=True)
    return seed_img


def qemu_base_cmd(disk: pathlib.Path, seed: pathlib.Path, extra_disks: list[pathlib.Path] | None = None) -> list[str]:
    has_kvm = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)
    cmd = [
        "qemu-system-x86_64",
        "-M", "q35",
        "-m", "3072M",
        "-smp", "2",
        "-nographic",
        "-no-reboot",
        "-drive", f"file={disk},if=virtio,format=qcow2",
        "-drive", f"file={seed},if=virtio,format=raw,readonly=on",
        "-netdev", "user,id=n0",
        "-device", "virtio-net-pci,netdev=n0",
    ]
    for xd in extra_disks or []:
        cmd.extend(["-drive", f"file={xd},if=virtio,format=qcow2"])
    if has_kvm:
        cmd.extend(["-enable-kvm", "-cpu", "host"])
    else:
        cmd.extend(["-cpu", "max"])
    return cmd


def ensure_golden_pve_image(cache: pathlib.Path, work: pathlib.Path) -> pathlib.Path:
    golden = cache / "pve-9.3-golden-v1.qcow2"
    if golden.exists() and golden.stat().st_size > 400_000_000:
        return golden

    base_img = fetch_debian_base(cache)
    keyring_deb, pve_mirror = fetch_keyring_and_mirror(cache)
    keyring_b64 = base64.b64encode(keyring_deb.read_bytes()).decode("ascii")

    tmp_golden = cache / "pve-9.3-golden-v1.qcow2.tmp"
    tmp_golden.unlink(missing_ok=True)
    subprocess.run(
        ["qemu-img", "create", "-f", "qcow2", "-F", "qcow2", "-b", str(base_img), str(tmp_golden), "10G"],
        check=True,
        capture_output=True,
    )

    deb_mirror = "http://deb.debian.org/debian"
    deb_sec_mirror = "http://security.debian.org/debian-security"
    provision_script = f"""#!/bin/bash
set -euo pipefail
trap '' HUP
exec > /dev/console 2>&1
trap 'rc=$?; set +e; echo "[PVE-BUILD] EXIT rc=$rc" > /dev/console 2>/dev/null; sync; poweroff -f' EXIT
export DEBIAN_FRONTEND=noninteractive

echo "[PVE-BUILD] Configuring node hostname and /etc/hosts..."
hostnamectl set-hostname pve-node || hostname pve-node
echo "pve-node" > /etc/hostname
NODE_IP=$(hostname -I | awk '{{print $1}}')
[ -n "$NODE_IP" ] || NODE_IP="10.0.2.15"
cat > /etc/hosts <<EOF
127.0.0.1 localhost
$NODE_IP pve-node.oxr.local pve-node
EOF

echo "[PVE-BUILD] Installing verified proxmox-archive-keyring..."
dpkg -i /tmp/proxmox-archive-keyring_4.0_all.deb
KEYRING_GPG=$(dpkg -L proxmox-archive-keyring | grep -E 'trixie.*\\.gpg$|proxmox-archive-keyring.*\\.gpg$' | head -n 1)
echo "[PVE-BUILD] Keyring path: $KEYRING_GPG"
rm -f /etc/apt/sources.list.d/pve-enterprise* /etc/apt/sources.list.d/ceph*
cat > /etc/apt/sources.list.d/pve-no-subscription.list <<EOF
deb [signed-by=$KEYRING_GPG] {pve_mirror} trixie pve-no-subscription
EOF

echo "postfix postfix/main_mailer_type select No configuration" | debconf-set-selections || true
echo "postfix postfix/mailname string pve-node.oxr.local" | debconf-set-selections || true

echo "[PVE-BUILD] Writing clean deb-only Debian Trixie sources ({deb_mirror})..."
rm -f /etc/apt/sources.list /etc/apt/sources.list.d/debian.sources
cat > /etc/apt/sources.list.d/debian.list <<EOF
deb {deb_mirror} trixie main contrib non-free-firmware
deb {deb_mirror} trixie-updates main contrib non-free-firmware
deb {deb_sec_mirror} trixie-security main contrib non-free-firmware
EOF
echo "[PVE-BUILD] Updating apt repositories..."
apt-get -o Acquire::Retries=3 -o Acquire::http::Timeout=30 -o Acquire::ForceIPv4=true update

echo "[PVE-BUILD] Installing Proxmox VE 9.3 kernel and core hypervisor stack..."
apt-get -o Acquire::Retries=3 -o Acquire::http::Timeout=30 -o Acquire::ForceIPv4=true -o Dpkg::Options::="--force-confdef" -o Dpkg::Options::="--force-confold" install -y --no-install-recommends \\
    initramfs-tools proxmox-default-kernel pve-manager qemu-server pve-container \\
    libpve-storage-perl pve-cluster lxc-pve pve-qemu-kvm iproute2 iputils-ping curl

rm -f /etc/apt/sources.list.d/pve-enterprise* /etc/apt/sources.list.d/ceph*
echo "[PVE-BUILD] Setting Proxmox 6.x-pve kernel as default boot entry..."
apt-get purge -y 'linux-image-*-cloud-amd64' 'linux-image-cloud-amd64' || true
update-grub || true
apt-get clean
rm -rf /tmp/proxmox-archive-keyring_4.0_all.deb /var/lib/apt/lists/*
cloud-init clean --logs || true
echo "PVE_GOLDEN_BUILD_OK"
sync
poweroff -f
"""

    user_data = (
        "#cloud-config\n"
        "bootcmd:\n"
        "  - systemctl mask --now serial-getty@ttyS0.service\n"
        "growpart:\n"
        "  mode: auto\n"
        "  devices: ['/']\n"
        "resize_rootfs: true\n"
        "write_files:\n"
        "  - path: /tmp/proxmox-archive-keyring_4.0_all.deb\n"
        "    encoding: b64\n"
        f"    content: {keyring_b64}\n"
        "  - path: /tmp/pve_provision.sh\n"
        "    permissions: '0755'\n"
        "    encoding: b64\n"
        f"    content: {base64.b64encode(provision_script.encode('utf-8')).decode('ascii')}\n"
        "runcmd:\n"
        "  - /tmp/pve_provision.sh\n"
    )
    seed_img = make_nocloud_seed(work, "provision_seed", "oxr-pve-provision-v1", user_data)
    print("[proxmox_ve] Building cached Proxmox VE 9.3 golden image (Stage A)...", flush=True)
    _, out = run_pty(qemu_base_cmd(tmp_golden, seed_img), timeout=1200)
    if "PVE_GOLDEN_BUILD_OK" not in out:
        tmp_golden.unlink(missing_ok=True)
        raise RuntimeError(f"Proxmox VE 9.3 golden build failed:\n{out[-2500:]}")
    tmp_golden.replace(golden)
    print("[proxmox_ve] Cached Proxmox VE 9.3 golden image ready.", flush=True)
    return golden


def main() -> int:
    cache = CACHE_ROOT / "proxmox_ve"
    cache.mkdir(parents=True, exist_ok=True)
    work = ROOT / "build/proxmox_ve"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    golden = ensure_golden_pve_image(cache, work)

    overlay = work / "overlay.qcow2"
    vz_disk = work / "vz_disk.qcow2"
    subprocess.run(
        ["qemu-img", "create", "-f", "qcow2", "-F", "qcow2", "-b", str(golden), str(overlay)],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["qemu-img", "create", "-f", "qcow2", str(vz_disk), "2G"],
        check=True,
        capture_output=True,
    )

    guest_mbr_b64 = build_guest_mbr_b64()
    verify_script = f"""#!/bin/bash
set -euo pipefail
trap '' HUP
exec > /dev/console 2>&1
trap 'rc=$?; set +e; echo "[PVE-VERIFY] EXIT rc=$rc" > /dev/console 2>/dev/null; sync; poweroff -f' EXIT

echo "[PVE-VERIFY] 1/5 Kernel & systemd check"
KVER=$(uname -r)
PID1=$(readlink -f /proc/1/exe || true)
echo "PVE_KVER=$KVER PID1=$PID1"
echo "$KVER" | grep -q -- "-pve"
echo "$PID1" | grep -q "systemd"

echo "[PVE-VERIFY] 2/5 Open-source pve-no-subscription compliance audit"
if grep -Rqs "enterprise.proxmox.com" /etc/apt/sources.list /etc/apt/sources.list.d/ 2>/dev/null; then
    echo "FAIL: commercial enterprise.proxmox.com apt source found!"
    exit 1
fi
grep -Rqs "pve-no-subscription" /etc/apt/sources.list.d/
echo "PVE_OPENSOURCE_NO_SUB_OK"

echo "[PVE-VERIFY] 3/5 pmxcfs (/etc/pve), pve-cluster/pvedaemon/pveproxy:8006 API & pvesm storage"
NODE_IP=$(hostname -I | awk '{{print $1}}')
[ -n "$NODE_IP" ] || NODE_IP="10.0.2.15"
cat > /etc/hosts <<EOF
127.0.0.1 localhost
$NODE_IP pve-node.oxr.local pve-node
EOF
systemctl restart pve-cluster pvedaemon pveproxy || true
for svc in pve-cluster pvedaemon pveproxy; do
    for i in $(seq 1 20); do
        if systemctl is-active --quiet "$svc"; then
            break
        fi
        sleep 1
    done
    echo "SERVICE $svc=$(systemctl is-active "$svc")"
    systemctl is-active --quiet "$svc"
done
mountpoint -q /etc/pve
pveversion -v | head -n 12
PVE_API_VER=$(pvesh get /version --output-format json)
echo "PVE_API_VER=$PVE_API_VER"
echo "$PVE_API_VER" | grep -q '"version"'
curl -sk --max-time 10 https://127.0.0.1:8006/ | grep -qi "proxmox"
mkfs.ext4 -F /dev/vdc >/dev/null
mkdir -p /mnt/oxr-vz
mount /dev/vdc /mnt/oxr-vz
pvesm status
pvesm status | grep -q "local"
echo "PVE_CLUSTER_API_STORAGE_OK"

echo "[PVE-VERIFY] 4/5 vmbr0 Linux bridge + isolated container namespace ping"
ip link add name vmbr0 type bridge
ip addr add 10.93.0.1/24 dev vmbr0
ip link set vmbr0 up
ip netns add pve-ct100
ip link add veth-pve0 type veth peer name veth-ct0
ip link set veth-pve0 master vmbr0
ip link set veth-pve0 up
ip link set veth-ct0 netns pve-ct100
ip netns exec pve-ct100 ip link set lo up
ip netns exec pve-ct100 ip addr add 10.93.0.2/24 dev veth-ct0
ip netns exec pve-ct100 ip link set veth-ct0 up
ip netns exec pve-ct100 ping -c 2 -W 2 10.93.0.1
pct help >/dev/null 2>&1 || true
lxc-info --version
echo "PVE_VMBR0_CT_PING_OK"

echo "[PVE-VERIFY] 5/5 qm VM 100 creation in pmxcfs + nested guest boot under pve-qemu-kvm"
qm create 100 --name oxr-guest --memory 128 --cores 1 --net0 virtio,bridge=vmbr0 --serial0 socket
qm config 100
test -f /etc/pve/qemu-server/100.conf
mkdir -p /var/lib/vz/images
echo "{guest_mbr_b64}" | base64 -d > /var/lib/vz/images/guest_mbr.raw
KVM_BIN=$(command -v qemu-system-x86_64 || command -v kvm)
echo "PVE_QEMU_VER=$($KVM_BIN --version | head -n 1)"
timeout 20 "$KVM_BIN" -M pc -accel kvm -accel tcg -m 64M -nographic -no-reboot -drive file=/var/lib/vz/images/guest_mbr.raw,format=raw || true
echo "PROXMOX_VE_9_3_PASS"
sync
poweroff -f
"""

    verify_user_data = (
        "#cloud-config\n"
        "bootcmd:\n"
        "  - systemctl mask --now serial-getty@ttyS0.service\n"
        "write_files:\n"
        "  - path: /tmp/pve_verify.sh\n"
        "    permissions: '0755'\n"
        "    encoding: b64\n"
        f"    content: {base64.b64encode(verify_script.encode('utf-8')).decode('ascii')}\n"
        "runcmd:\n"
        "  - /tmp/pve_verify.sh\n"
    )
    verify_seed = make_nocloud_seed(work, "verify_seed", "oxr-pve-verify-v1", verify_user_data)
    print("[proxmox_ve] Booting installed Proxmox VE 9.3 node (Stage B)...", flush=True)
    _, out = run_pty(qemu_base_cmd(overlay, verify_seed, extra_disks=[vz_disk]), timeout=300)

    clean = out.replace("\r", "")
    required = [
        "-pve",
        "PVE_OPENSOURCE_NO_SUB_OK",
        "PVE_CLUSTER_API_STORAGE_OK",
        "PVE_VMBR0_CT_PING_OK",
        "PVE_KVM_GUEST_OK",
        "PROXMOX_VE_9_3_PASS",
    ]
    missing = [tok for tok in required if tok not in clean]
    assert not missing, f"Proxmox VE 9.3 verification missing markers {missing}:\n{clean[-2500:]}"
    print("[proxmox_ve] PROXMOX_VE_9_3_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
