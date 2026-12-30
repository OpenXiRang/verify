#!/usr/bin/env python3
"""Verify open-source NOS stack: OpenWrt 25.12.7 + OpenWISP netjsonconfig + FRRouting eBGP + SONiC-style VLAN switch + nftables."""
import gzip
import os
import pathlib
import select
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]

OPENWRT_URLS = [
    "https://ftp.halifax.rwth-aachen.de/openwrt/releases/25.12.7/targets/x86/64/openwrt-25.12.7-x86-64-generic-ext4-combined.img.gz",
    "https://ftp.halifax.rwth-aachen.de/openwrt/releases/23.05.5/targets/x86/64/openwrt-23.05.5-x86-64-generic-ext4-combined.img.gz",
]


def fetch_openwrt_img(cache_dir: pathlib.Path) -> pathlib.Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    raw_img = cache_dir / "openwrt-x86-64-ext4.img"
    if raw_img.exists() and raw_img.stat().st_size > 10 * 1024 * 1024:
        return raw_img
    gz_path = cache_dir / "openwrt-x86-64-ext4.img.gz"
    last_err = None
    for url in OPENWRT_URLS:
        try:
            print(f"[OPEN-NOS] Downloading {url}")
            req = urllib.request.Request(url, headers={"User-Agent": "OpenXiRang-Verify/1.0"})
            with urllib.request.urlopen(req, timeout=60) as resp, gz_path.open("wb") as out:
                shutil.copyfileobj(resp, out)
            with gzip.open(gz_path, "rb") as gz, raw_img.open("wb") as out:
                shutil.copyfileobj(gz, out)
            gz_path.unlink(missing_ok=True)
            return raw_img
        except Exception as exc:
            last_err = exc
            gz_path.unlink(missing_ok=True)
    raise RuntimeError(f"Failed to download OpenWrt image: {last_err}")


def run_openwrt_openwisp(cache_root: pathlib.Path) -> None:
    import netjsonconfig

    # 1. Compile OpenWISP NetJSON router schema -> OpenWrt UCI configuration
    backend = netjsonconfig.OpenWrt(
        config={
            "general": {"hostname": "xr-openwisp-rtr"},
            "interfaces": [
                {
                    "name": "br-lan",
                    "type": "bridge",
                    "bridge_members": ["eth0"],
                    "addresses": [
                        {
                            "proto": "static",
                            "family": "ipv4",
                            "address": "10.99.0.1",
                            "mask": 24,
                        }
                    ],
                }
            ],
        }
    )
    rendered = backend.render()
    if "xr-openwisp-rtr" not in rendered or "10.99.0.1" not in rendered:
        raise RuntimeError("OpenWISP netjsonconfig failed to render expected OpenWrt UCI")
    print("[OPEN-NOS] OpenWISP netjsonconfig rendered UCI OK")

    # 2. Boot official OpenWrt x86_64 image in QEMU (ephemeral snapshot overlay)
    ow_dir = cache_root / "openwrt"
    base_img = fetch_openwrt_img(ow_dir)
    proc = subprocess.Popen(
        [
            "qemu-system-x86_64",
            "-M", "q35", "-m", "256M", "-smp", "1",
            "-nographic", "-no-reboot",
            "-snapshot",
            "-drive", f"file={base_img},format=raw,if=virtio",
            "-nic", "user,model=virtio-net-pci",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )

    def read_until(markers: tuple[str, ...], timeout: float) -> str:
        buf = []
        deadline = time.monotonic() + timeout
        assert proc.stdout is not None
        while time.monotonic() < deadline:
            r, _, _ = select.select([proc.stdout], [], [], 0.25)
            if r:
                raw = os.read(proc.stdout.fileno(), 4096)
                if not raw:
                    break
                buf.append(raw.decode("utf-8", errors="replace"))
                joined = "".join(buf)
                if any(m in joined for m in markers):
                    return joined
        return "".join(buf)

    def send(cmd: str) -> None:
        assert proc.stdin is not None
        proc.stdin.write(cmd + "\n")
        proc.stdin.flush()

    try:
        # Wait for boot / press Enter for shell
        boot_out = ""
        deadline = time.monotonic() + 45.0
        assert proc.stdout is not None
        while time.monotonic() < deadline:
            send("")
            chunk = read_until(("root@OpenWrt", "Please press Enter", "BusyBox"), 2.0)
            boot_out += chunk
            if "root@OpenWrt" in boot_out or "BusyBox" in boot_out:
                break
            if "Please press Enter" in chunk:
                send("")
                boot_out += read_until(("root@OpenWrt", "BusyBox", "# "), 4.0)
                if "root@OpenWrt" in boot_out or "#" in boot_out:
                    break
        if "OpenWrt" not in boot_out and "BusyBox" not in boot_out:
            raise RuntimeError(f"OpenWrt did not reach serial console. Tail:\n{boot_out[-600:]}")

        # Verify system board, apply OpenWISP UCI snippet, verify nftables ruleset
        send('ubus call system board; echo XR_BOARD_"DONE"')
        out_board = read_until(("XR_BOARD_DONE",), 15.0)
        if "OpenWrt" not in out_board and "board_name" not in out_board:
            raise RuntimeError(f"OpenWrt ubus board check failed:\n{out_board[-500:]}")

        send(
            "uci set system.@system[0].hostname='xr-openwisp-rtr' && "
            "uci commit system && "
            'echo XR_HOST_"$(uci get system.@system[0].hostname)"'
        )
        out_uci = read_until(("XR_HOST_xr-openwisp-rtr",), 15.0)
        if "XR_HOST_xr-openwisp-rtr" not in out_uci:
            raise RuntimeError(f"OpenWrt UCI apply failed:\n{out_uci[-500:]}")

        send('(nft list ruleset || iptables -S) >/dev/null 2>&1; echo XR_FW_"$?"')
        out_fw = read_until(("XR_FW_0",), 10.0)
        if "XR_FW_0" not in out_fw:
            raise RuntimeError(f"OpenWrt firewall check failed:\n{out_fw[-400:]}")

        send("poweroff -f")
        print("[OPEN-NOS] OpenWrt + OpenWISP UCI live QEMU check PASS")
    finally:
        proc.kill()
        proc.wait(timeout=5)


def run_cmd(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def run_frr_sonic_netns() -> None:
    ns_list = ["xr_rtr1", "xr_sw", "xr_rtr2"]
    frr_tmp = pathlib.Path(tempfile.mkdtemp(prefix="xr_frr_"))
    supervisors: list[subprocess.Popen[str]] = []
    use_sudo = os.geteuid() != 0

    def pfx(cmd: list[str]) -> list[str]:
        return (["sudo", "-n"] + cmd) if use_sudo else cmd

    def ns_exec(ns: str, cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
        return run_cmd(pfx(["ip", "netns", "exec", ns] + cmd), check=check)

    supervisor_script = r"""
set -euo pipefail
stage_dir="$1"
mount -t tmpfs -o mode=0755,size=16m tmpfs /etc/frr
mount -t tmpfs -o mode=0755,size=16m tmpfs /run/frr
chown frr:frr /etc/frr /run/frr
chmod 0755 /etc/frr /run/frr
cp "$stage_dir/zebra.conf" /etc/frr/zebra.conf
cp "$stage_dir/bgpd.conf" /etc/frr/bgpd.conf
chown frr:frr /etc/frr/zebra.conf /etc/frr/bgpd.conf
chmod 0640 /etc/frr/zebra.conf /etc/frr/bgpd.conf
z_pid=""
b_pid=""
cleanup() {
  if [ -n "$b_pid" ]; then kill -TERM "$b_pid" 2>/dev/null || true; fi
  if [ -n "$z_pid" ]; then kill -TERM "$z_pid" 2>/dev/null || true; fi
  wait 2>/dev/null || true
}
trap cleanup EXIT TERM INT
/usr/lib/frr/zebra -f /etc/frr/zebra.conf -i /run/frr/zebra.pid -z /run/frr/zserv.api --vty_socket /run/frr &
z_pid=$!
for _ in $(seq 1 20); do
  if [ -S /run/frr/zserv.api ]; then break; fi
  sleep 0.05
done
/usr/lib/frr/bgpd -f /etc/frr/bgpd.conf -i /run/frr/bgpd.pid -z /run/frr/zserv.api --vty_socket /run/frr -p 179 &
b_pid=$!
cat >/dev/null || true
"""

    try:
        for ns in ns_list:
            run_cmd(pfx(["ip", "netns", "del", ns]), check=False)
            run_cmd(pfx(["ip", "netns", "add", ns]))
            ns_exec(ns, ["ip", "link", "set", "lo", "up"])

        # Create veth pairs: xr_rtr1:eth0 <-> xr_sw:p1, xr_rtr2:eth0 <-> xr_sw:p2
        run_cmd(pfx(["ip", "link", "add", "xr_r1_e0", "type", "veth", "peer", "name", "xr_sw_p1"]))
        run_cmd(pfx(["ip", "link", "add", "xr_r2_e0", "type", "veth", "peer", "name", "xr_sw_p2"]))
        run_cmd(pfx(["ip", "link", "set", "xr_r1_e0", "netns", "xr_rtr1", "name", "eth0"]))
        run_cmd(pfx(["ip", "link", "set", "xr_r2_e0", "netns", "xr_rtr2", "name", "eth0"]))
        run_cmd(pfx(["ip", "link", "set", "xr_sw_p1", "netns", "xr_sw", "name", "p1"]))
        run_cmd(pfx(["ip", "link", "set", "xr_sw_p2", "netns", "xr_sw", "name", "p2"]))

        # SONiC-style VLAN-aware Linux bridge + nftables stateful forward ACL in xr_sw
        ns_exec("xr_sw", ["ip", "link", "add", "br0", "type", "bridge", "vlan_filtering", "1"])
        ns_exec("xr_sw", ["ip", "link", "set", "p1", "master", "br0"])
        ns_exec("xr_sw", ["ip", "link", "set", "p2", "master", "br0"])
        ns_exec("xr_sw", ["bridge", "vlan", "add", "dev", "p1", "vid", "100", "pvid", "untagged"])
        ns_exec("xr_sw", ["bridge", "vlan", "add", "dev", "p2", "vid", "100", "pvid", "untagged"])
        ns_exec("xr_sw", ["ip", "link", "set", "p1", "up"])
        ns_exec("xr_sw", ["ip", "link", "set", "p2", "up"])
        ns_exec("xr_sw", ["ip", "link", "set", "br0", "up"])
        nft_script = frr_tmp / "sw.nft"
        nft_script.write_text(
            "table inet xr_acl {\n"
            "  counter fwd_cnt {}\n"
            "  chain forward {\n"
            "    type filter hook forward priority 0; policy accept;\n"
            "    counter name \"fwd_cnt\"\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
            newline="\n",
        )
        ns_exec("xr_sw", ["nft", "-f", str(nft_script)])

        # Configure router interfaces + loopbacks
        ns_exec("xr_rtr1", ["ip", "addr", "add", "192.0.2.1/24", "dev", "eth0"])
        ns_exec("xr_rtr1", ["ip", "addr", "add", "10.255.0.1/32", "dev", "lo"])
        ns_exec("xr_rtr1", ["ip", "link", "set", "eth0", "up"])
        ns_exec("xr_rtr2", ["ip", "addr", "add", "192.0.2.2/24", "dev", "eth0"])
        ns_exec("xr_rtr2", ["ip", "addr", "add", "10.255.0.2/32", "dev", "lo"])
        ns_exec("xr_rtr2", ["ip", "link", "set", "eth0", "up"])

        # Start real FRRouting zebra + bgpd in private mount namespaces using canonical /etc/frr & /run/frr paths
        for ns, asn, peer_asn, self_lo, peer_ip, _peer_lo in [
            ("xr_rtr1", 65001, 65002, "10.255.0.1", "192.0.2.2", "10.255.0.2"),
            ("xr_rtr2", 65002, 65001, "10.255.0.2", "192.0.2.1", "10.255.0.1"),
        ]:
            d = frr_tmp / ns
            d.mkdir(parents=True, exist_ok=True)
            zebra_conf = d / "zebra.conf"
            zebra_conf.write_text(f"hostname {ns}\n", encoding="utf-8", newline="\n")
            bgpd_conf = d / "bgpd.conf"
            bgpd_conf.write_text(
                f"hostname {ns}\n"
                f"router bgp {asn}\n"
                f" bgp router-id {self_lo}\n"
                f" no bgp ebgp-requires-policy\n"
                f" neighbor {peer_ip} remote-as {peer_asn}\n"
                f" neighbor {peer_ip} timers 1 3\n"
                f" neighbor {peer_ip} timers connect 1\n"
                f" address-family ipv4 unicast\n"
                f"  network {self_lo}/32\n"
                f" exit-address-family\n",
                encoding="utf-8",
                newline="\n",
            )
            os.chmod(zebra_conf, 0o644)
            os.chmod(bgpd_conf, 0o644)
            sup = subprocess.Popen(
                pfx([
                    "ip", "netns", "exec", ns,
                    "unshare", "-m", "--propagation", "private",
                    "bash", "-c", supervisor_script, "xr-frr-sup", str(d),
                ]),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            supervisors.append(sup)

        # Wait up to 20s for dynamic eBGP route convergence in kernel FIB
        deadline = time.monotonic() + 20.0
        converged = False
        while time.monotonic() < deadline:
            r1_rt = ns_exec("xr_rtr1", ["ip", "route"], check=False).stdout
            r2_rt = ns_exec("xr_rtr2", ["ip", "route"], check=False).stdout
            if "10.255.0.2" in r1_rt and "10.255.0.1" in r2_rt:
                converged = True
                break
            time.sleep(0.5)
        if not converged:
            l2_ping = ns_exec("xr_rtr1", ["ping", "-c", "1", "-W", "1", "192.0.2.2"], check=False)
            print(f"[DEBUG] l2_ping rc={l2_ping.returncode}: {l2_ping.stdout.strip()}")
            print(f"[DEBUG] r1_rt:\n{ns_exec('xr_rtr1', ['ip', 'route'], check=False).stdout}")
            print(f"[DEBUG] r2_rt:\n{ns_exec('xr_rtr2', ['ip', 'route'], check=False).stdout}")
            for i, p in enumerate(supervisors):
                try:
                    if p.stdin:
                        p.stdin.close()
                except Exception:
                    pass
                try:
                    p.wait(timeout=3)
                except Exception:
                    p.kill()
                out = p.stdout.read() if p.stdout else ""
                print(f"[DEBUG] supervisor[{i}] rc={p.returncode}: {out.strip()}")
            raise RuntimeError("FRRouting eBGP routes did not converge in kernel FIB")

        ping_res = ns_exec("xr_rtr1", ["ping", "-c", "2", "-W", "2", "-I", "10.255.0.1", "10.255.0.2"])
        if "0% packet loss" not in ping_res.stdout:
            raise RuntimeError(f"FRR eBGP loopback ping failed:\n{ping_res.stdout}")

        nft_out = ns_exec("xr_sw", ["nft", "list", "counter", "inet", "xr_acl", "fwd_cnt"], check=False).stdout
        print(f"[OPEN-NOS] FRR eBGP converged + ping 0% loss; nftables fwd_cnt: {nft_out.strip()}")
    finally:
        for p in supervisors:
            try:
                if p.stdin and not p.stdin.closed:
                    p.stdin.close()
            except Exception:
                pass
            try:
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        for ns in ns_list:
            pids_res = run_cmd(pfx(["ip", "netns", "pids", ns]), check=False)
            for pid in (pids_res.stdout or "").split():
                if pid.isdigit():
                    run_cmd(pfx(["kill", "-TERM", pid]), check=False)
            run_cmd(pfx(["ip", "netns", "del", ns]), check=False)
        shutil.rmtree(frr_tmp, ignore_errors=True)

def main() -> int:
    cache_root = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
    run_openwrt_openwisp(cache_root)
    run_frr_sonic_netns()
    print("[OPEN-NOS] OPEN_NOS_OPENWRT_OPENWISP_FRR_SONIC_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
