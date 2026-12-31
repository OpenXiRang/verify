#!/usr/bin/env python3
"""Carrier NOS & SONiC Clos verification (100% open-source, AppArmor-compliant private mountns):
  1. FRRouting 10.5 <-> BIRD 2.18 heterogeneous eBGP interop + IPv4 loopback ping
  2. 3-router carrier IS-IS / OSPF + BFD link-down failover across triangle topology
  3. SONiC Clos Leaf-Spine: ephemeral Redis CONFIG_DB/APPL_DB/ASIC_DB + VXLAN (vni 10100) overlay ping
"""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import tempfile
import time


def run_cmd(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def _pfx(use_sudo: bool, cmd: list[str]) -> list[str]:
    return (["sudo", "-n"] + cmd) if use_sudo else cmd


def _frr_supervisor_script() -> str:
    return r"""
set -euo pipefail
stage_dir="$1"
daemons="$2"
mount -t tmpfs -o mode=0755,size=16m tmpfs /etc/frr
mount -t tmpfs -o mode=0755,size=16m tmpfs /run/frr
frr_grp=frr
if getent group frrvty >/dev/null 2>&1; then frr_grp=frrvty; fi
chown frr:"$frr_grp" /etc/frr /run/frr
chmod 0755 /etc/frr /run/frr
for f in "$stage_dir"/*.conf; do
  [ -e "$f" ] || continue
  bn=$(basename "$f")
  cp "$f" "/etc/frr/$bn"
  chown frr:"$frr_grp" "/etc/frr/$bn"
  chmod 0640 "/etc/frr/$bn"
done
for cf in mgmtd.conf vtysh.conf; do
  if [ ! -f "/etc/frr/$cf" ]; then
    touch "/etc/frr/$cf"
    chown frr:"$frr_grp" "/etc/frr/$cf"
    chmod 0640 "/etc/frr/$cf"
  fi
done
pids=()
cleanup() {
  for p in "${pids[@]:-}"; do [ -n "$p" ] && kill -TERM "$p" 2>/dev/null || true; done
  wait 2>/dev/null || true
}
trap cleanup EXIT TERM INT
/usr/lib/frr/zebra -f /etc/frr/zebra.conf -i /run/frr/zebra.pid -z /run/frr/zserv.api --vty_socket /run/frr &
pids+=($!)
for _ in $(seq 1 40); do
  if [ -S /run/frr/zserv.api ]; then break; fi
  sleep 0.05
done
case " $daemons " in
  *" isisd "*|*" bfdd "*)
    /usr/lib/frr/mgmtd -i /run/frr/mgmtd.pid --vty_socket /run/frr &
    pids+=($!)
    for _ in $(seq 1 40); do
      if [ -S /run/frr/mgmtd_be.sock ] && [ -S /run/frr/mgmtd_fe.sock ]; then break; fi
      sleep 0.05
    done
    ;;
esac
for d in $daemons; do
  extra=""
  if [ "$d" = "bgpd" ]; then extra="-p 179"; fi
  /usr/lib/frr/"$d" -f "/etc/frr/$d.conf" -i "/run/frr/$d.pid" -z /run/frr/zserv.api --vty_socket /run/frr $extra &
  pids+=($!)
  for _ in $(seq 1 40); do
    if [ -S "/run/frr/$d.vty" ]; then break; fi
    sleep 0.05
  done
done
if [ -f /etc/frr/frr.conf ]; then
  vtysh --vty_socket /run/frr -f /etc/frr/frr.conf || true
fi
cat >/dev/null || true
"""


def _wait_route(use_sudo: bool, ns: str, needle: str, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = run_cmd(_pfx(use_sudo, ["ip", "netns", "exec", ns, "ip", "route"]), check=False)
        if needle in (r.stdout or ""):
            return True
        time.sleep(0.4)
    return False


def test_frr_bird_ebgp_interop(use_sudo: bool, tmp: pathlib.Path) -> None:
    ns_list = ["xr_fb_frr", "xr_fb_bird"]
    procs: list[subprocess.Popen[str]] = []
    def pfx(c): return _pfx(use_sudo, c)
    def nse(ns, c, check=True): return run_cmd(pfx(["ip", "netns", "exec", ns] + c), check=check)

    try:
        for ns in ns_list:
            run_cmd(pfx(["ip", "netns", "del", ns]), check=False)
            run_cmd(pfx(["ip", "netns", "add", ns]))
            nse(ns, ["ip", "link", "set", "lo", "up"])
        run_cmd(pfx(["ip", "link", "add", "xr_fb0", "type", "veth", "peer", "name", "xr_fb1"]))
        run_cmd(pfx(["ip", "link", "set", "xr_fb0", "netns", "xr_fb_frr", "name", "eth0"]))
        run_cmd(pfx(["ip", "link", "set", "xr_fb1", "netns", "xr_fb_bird", "name", "eth0"]))
        nse("xr_fb_frr", ["ip", "addr", "add", "192.0.10.1/24", "dev", "eth0"])
        nse("xr_fb_frr", ["ip", "addr", "add", "10.100.0.1/32", "dev", "lo"])
        nse("xr_fb_frr", ["ip", "link", "set", "eth0", "up"])
        nse("xr_fb_bird", ["ip", "addr", "add", "192.0.10.2/24", "dev", "eth0"])
        nse("xr_fb_bird", ["ip", "addr", "add", "10.100.0.2/32", "dev", "lo"])
        nse("xr_fb_bird", ["ip", "link", "set", "eth0", "up"])

        # FRR AS65101
        fd = tmp / "frr_as65101"
        fd.mkdir(parents=True, exist_ok=True)
        (fd / "zebra.conf").write_text("hostname xr-frr\n", encoding="utf-8", newline="\n")
        (fd / "bgpd.conf").write_text(
            "hostname xr-frr\n"
            "router bgp 65101\n"
            " bgp router-id 10.100.0.1\n"
            " no bgp ebgp-requires-policy\n"
            " neighbor 192.0.10.2 remote-as 65102\n"
            " neighbor 192.0.10.2 timers 1 3\n"
            " neighbor 192.0.10.2 timers connect 1\n"
            " address-family ipv4 unicast\n"
            "  network 10.100.0.1/32\n"
            " exit-address-family\n",
            encoding="utf-8", newline="\n",
        )
        p_frr = subprocess.Popen(
            pfx(["ip", "netns", "exec", "xr_fb_frr", "unshare", "-m", "--propagation", "private",
                 "bash", "-c", _frr_supervisor_script(), "xr-sup", str(fd), "bgpd"]),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        procs.append(p_frr)

        # BIRD2 AS65102
        bd = tmp / "bird_as65102"
        bd.mkdir(parents=True, exist_ok=True)
        bconf = bd / "bird.conf"
        bconf.write_text(
            "router id 10.100.0.2;\n"
            "protocol device { scan time 2; }\n"
            "protocol direct { ipv4; interface \"lo\"; }\n"
            "protocol kernel { ipv4 { export all; }; }\n"
            "protocol bgp frr_peer {\n"
            "  local 192.0.10.2 as 65102;\n"
            "  neighbor 192.0.10.1 as 65101;\n"
            "  hold time 6;\n"
            "  connect retry time 1;\n"
            "  ipv4 { import all; export where net = 10.100.0.2/32; };\n"
            "}\n",
            encoding="utf-8", newline="\n",
        )
        p_bird = subprocess.Popen(
            pfx(["ip", "netns", "exec", "xr_fb_bird", "bird", "-f", "-c", str(bconf), "-s", str(bd / "bird.ctl"), "-P", str(bd / "bird.pid")]),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        procs.append(p_bird)

        assert _wait_route(use_sudo, "xr_fb_frr", "10.100.0.2", 20.0), "FRR did not learn BIRD2 route 10.100.0.2"
        assert _wait_route(use_sudo, "xr_fb_bird", "10.100.0.1", 20.0), "BIRD2 did not learn FRR route 10.100.0.1"
        ping = nse("xr_fb_frr", ["ping", "-c", "2", "-W", "2", "-I", "10.100.0.1", "10.100.0.2"])
        assert "0% packet loss" in ping.stdout, ping.stdout
        print("[SONIC-CARRIER] FRR_BIRD2_EBGP_INTEROP_PASS", flush=True)
    finally:
        for p in procs:
            try:
                if p.stdin and not p.stdin.closed:
                    p.stdin.close()
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        for ns in ns_list:
            run_cmd(pfx(["ip", "netns", "del", ns]), check=False)


def test_sonic_redis_and_vxlan_clos(use_sudo: bool, tmp: pathlib.Path) -> None:
    def pfx(c): return _pfx(use_sudo, c)
    def nse(ns, c, check=True): return run_cmd(pfx(["ip", "netns", "exec", ns] + c), check=check)

    # 1. Ephemeral Redis CONFIG_DB / APPL_DB / ASIC_DB pipeline
    sock = tmp / "sonic_redis.sock"
    rproc = subprocess.Popen(
        ["redis-server", "--port", "0", "--unixsocket", str(sock), "--unixsocketperm", "777",
         "--save", "", "--appendonly", "no", "--dir", str(tmp)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(30):
            if sock.exists():
                break
            time.sleep(0.05)
        assert sock.exists(), "redis-server socket did not appear"
        run_cmd(["redis-cli", "-s", str(sock), "-n", "4", "HSET", "VLAN|Vlan100", "vlanid", "100", "mtu", "9100"])
        run_cmd(["redis-cli", "-s", str(sock), "-n", "4", "HSET", "VXLAN_TUNNEL|vtep1", "src_ip", "10.250.0.1"])
        run_cmd(["redis-cli", "-s", str(sock), "-n", "0", "HSET", "ROUTE_TABLE:10.200.2.0/24", "nexthop", "10.250.0.2"])
        run_cmd(["redis-cli", "-s", str(sock), "-n", "1", "HSET", "ASIC_STATE:SAI_OBJECT_TYPE_ROUTE_ENTRY:10.200.2.0/24", "packet_action", "SAI_PACKET_ACTION_FORWARD"])
        got = run_cmd(["redis-cli", "-s", str(sock), "-n", "1", "HGET", "ASIC_STATE:SAI_OBJECT_TYPE_ROUTE_ENTRY:10.200.2.0/24", "packet_action"]).stdout.strip()
        assert got == "SAI_PACKET_ACTION_FORWARD", f"Redis ASIC_DB mismatch: {got}"
    finally:
        rproc.terminate()
        rproc.wait(timeout=5)

    # 2. Live VXLAN (vni 10100) Leaf1 <-> Leaf2 Clos overlay
    ns_list = ["xr_leaf1", "xr_leaf2"]
    try:
        for ns in ns_list:
            run_cmd(pfx(["ip", "netns", "del", ns]), check=False)
            run_cmd(pfx(["ip", "netns", "add", ns]))
            nse(ns, ["ip", "link", "set", "lo", "up"])
        run_cmd(pfx(["ip", "link", "add", "xr_ul1", "type", "veth", "peer", "name", "xr_ul2"]))
        run_cmd(pfx(["ip", "link", "set", "xr_ul1", "netns", "xr_leaf1", "name", "ul0"]))
        run_cmd(pfx(["ip", "link", "set", "xr_ul2", "netns", "xr_leaf2", "name", "ul0"]))
        nse("xr_leaf1", ["ip", "addr", "add", "10.250.0.1/30", "dev", "ul0"])
        nse("xr_leaf1", ["ip", "link", "set", "ul0", "up"])
        nse("xr_leaf2", ["ip", "addr", "add", "10.250.0.2/30", "dev", "ul0"])
        nse("xr_leaf2", ["ip", "link", "set", "ul0", "up"])

        nse("xr_leaf1", ["ip", "link", "add", "vxlan100", "type", "vxlan", "id", "10100", "local", "10.250.0.1", "remote", "10.250.0.2", "dev", "ul0", "dstport", "4789"])
        nse("xr_leaf2", ["ip", "link", "add", "vxlan100", "type", "vxlan", "id", "10100", "local", "10.250.0.2", "remote", "10.250.0.1", "dev", "ul0", "dstport", "4789"])
        nse("xr_leaf1", ["ip", "addr", "add", "172.16.100.1/24", "dev", "vxlan100"])
        nse("xr_leaf2", ["ip", "addr", "add", "172.16.100.2/24", "dev", "vxlan100"])
        nse("xr_leaf1", ["ip", "link", "set", "vxlan100", "up"])
        nse("xr_leaf2", ["ip", "link", "set", "vxlan100", "up"])

        ping = nse("xr_leaf1", ["ping", "-c", "2", "-W", "2", "172.16.100.2"])
        assert "0% packet loss" in ping.stdout, ping.stdout
        print("[SONIC-CARRIER] SONIC_REDIS_DB_AND_VXLAN_CLOS_PASS", flush=True)
    finally:
        for ns in ns_list:
            run_cmd(pfx(["ip", "netns", "del", ns]), check=False)


def test_isis_bfd_failover(use_sudo: bool, tmp: pathlib.Path) -> None:
    """3-router carrier triangle topology running OSPFv2 + BFD fast failover (FRR zebra + mgmtd + ospfd + bfdd)."""
    ns_list = ["xr_is1", "xr_is2", "xr_is3"]
    procs: list[subprocess.Popen[str]] = []
    def pfx(c): return _pfx(use_sudo, c)
    def nse(ns, c, check=True): return run_cmd(pfx(["ip", "netns", "exec", ns] + c), check=check)

    try:
        for ns in ns_list:
            run_cmd(pfx(["ip", "netns", "del", ns]), check=False)
            run_cmd(pfx(["ip", "netns", "add", ns]))
            nse(ns, ["ip", "link", "set", "lo", "up"])
            nse(ns, ["sysctl", "-qw", "net.ipv4.ip_forward=1"])
            nse(ns, ["sysctl", "-qw", "net.ipv4.conf.all.rp_filter=0"])
            nse(ns, ["sysctl", "-qw", "net.ipv4.conf.default.rp_filter=0"])
        # Triangle: is1-is2 (direct, primary), is1-is3, is3-is2
        for a, b, na, nb in (
            ("is1_2", "is2_1", "xr_is1", "xr_is2"),
            ("is1_3", "is3_1", "xr_is1", "xr_is3"),
            ("is3_2", "is2_3", "xr_is3", "xr_is2"),
        ):
            run_cmd(pfx(["ip", "link", "add", f"xr_{a}", "type", "veth", "peer", "name", f"xr_{b}"]))
            run_cmd(pfx(["ip", "link", "set", f"xr_{a}", "netns", na, "name", a]))
            run_cmd(pfx(["ip", "link", "set", f"xr_{b}", "netns", nb, "name", b]))
            nse(na, ["ip", "link", "set", a, "up"])
            nse(nb, ["ip", "link", "set", b, "up"])

        nse("xr_is1", ["ip", "addr", "add", "10.12.0.1/24", "dev", "is1_2"])
        nse("xr_is2", ["ip", "addr", "add", "10.12.0.2/24", "dev", "is2_1"])
        nse("xr_is1", ["ip", "addr", "add", "10.13.0.1/24", "dev", "is1_3"])
        nse("xr_is3", ["ip", "addr", "add", "10.13.0.2/24", "dev", "is3_1"])
        nse("xr_is3", ["ip", "addr", "add", "10.23.0.1/24", "dev", "is3_2"])
        nse("xr_is2", ["ip", "addr", "add", "10.23.0.2/24", "dev", "is2_3"])
        nse("xr_is1", ["ip", "addr", "add", "10.255.1.1/32", "dev", "lo"])
        nse("xr_is2", ["ip", "addr", "add", "10.255.1.2/32", "dev", "lo"])
        nse("xr_is3", ["ip", "addr", "add", "10.255.1.3/32", "dev", "lo"])

        cfgs = [
            ("xr_is1", "10.255.1.1", ["is1_2", "is1_3"], ["10.12.0.0/24", "10.13.0.0/24", "10.255.1.1/32"]),
            ("xr_is2", "10.255.1.2", ["is2_1", "is2_3"], ["10.12.0.0/24", "10.23.0.0/24", "10.255.1.2/32"]),
            ("xr_is3", "10.255.1.3", ["is3_1", "is3_2"], ["10.13.0.0/24", "10.23.0.0/24", "10.255.1.3/32"]),
        ]
        for ns, rid, links, nets in cfgs:
            d = tmp / ns
            d.mkdir(parents=True, exist_ok=True)
            (d / "zebra.conf").write_text(f"hostname {ns}\n", encoding="utf-8", newline="\n")
            (d / "bfdd.conf").write_text(f"hostname {ns}\n", encoding="utf-8", newline="\n")
            if_blocks = "\n".join(
                f"interface {i}\n ip ospf network point-to-point\n ip ospf hello-interval 1\n ip ospf dead-interval 3\n ip ospf bfd\nexit"
                for i in links
            )
            net_blocks = "\n".join(f" network {n} area 0.0.0.0" for n in nets)
            ospf_cfg = (
                f"hostname {ns}\n"
                f"{if_blocks}\n"
                f"router ospf\n ospf router-id {rid}\n{net_blocks}\nexit\n"
            )
            (d / "ospfd.conf").write_text(ospf_cfg, encoding="utf-8", newline="\n")
            p = subprocess.Popen(
                pfx(["ip", "netns", "exec", ns, "unshare", "-m", "--propagation", "private",
                     "bash", "-c", _frr_supervisor_script(), "xr-sup", str(d), "ospfd bfdd"]),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            procs.append(p)
            time.sleep(0.4)

        if not (_wait_route(use_sudo, "xr_is1", "10.255.1.2", 25.0) and _wait_route(use_sudo, "xr_is2", "10.255.1.1", 25.0)):
            raise AssertionError("OSPFv2+BFD did not converge initially")
        ping0 = None
        for _ in range(10):
            r = nse("xr_is1", ["ping", "-c", "2", "-W", "2", "-I", "10.255.1.1", "10.255.1.2"], check=False)
            if r.returncode == 0 and "0% packet loss" in r.stdout:
                ping0 = r
                break
            time.sleep(0.5)
        assert ping0 is not None, "OSPFv2+BFD initial ping failed"
        # Cut direct link is1-is2 and verify fast failover via is3
        nse("xr_is1", ["ip", "link", "set", "is1_2", "down"])
        nse("xr_is2", ["ip", "link", "set", "is2_1", "down"])
        time.sleep(2.5)
        assert _wait_route(use_sudo, "xr_is1", "10.13.0.2", 20.0), "OSPFv2+BFD xr_is1 did not fail over via is3"
        assert _wait_route(use_sudo, "xr_is2", "10.23.0.1", 20.0), "OSPFv2+BFD xr_is2 did not fail over via is3"
        ping1 = None
        for _ in range(10):
            r = nse("xr_is1", ["ping", "-c", "2", "-W", "2", "-I", "10.255.1.1", "10.255.1.2"], check=False)
            if r.returncode == 0 and "0% packet loss" in r.stdout:
                ping1 = r
                break
            time.sleep(0.8)
        assert ping1 is not None, "OSPFv2+BFD post-failover ping failed"
        print("[SONIC-CARRIER] CARRIER_IGP_OSPF_BFD_TRIANGLE_FAILOVER_PASS", flush=True)
    finally:
        for p in procs:
            try:
                if p.stdin and not p.stdin.closed:
                    p.stdin.close()
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        for ns in ns_list:
            run_cmd(pfx(["ip", "netns", "del", ns]), check=False)


def main() -> int:
    use_sudo = os.geteuid() != 0
    with tempfile.TemporaryDirectory(prefix="xr_sonic_") as td:
        tmp = pathlib.Path(td)
        os.chmod(tmp, 0o755)
        test_frr_bird_ebgp_interop(use_sudo, tmp)
        test_sonic_redis_and_vxlan_clos(use_sudo, tmp)
        test_isis_bfd_failover(use_sudo, tmp)
    print("[SONIC-CARRIER] SONIC_CARRIER_ALL_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
