#!/usr/bin/env python3
"""Verify Linux 2-cgroup v2 + namespace container isolation and real Prometheus (p8s) distributed cluster scraping."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from qemu_util import download, run_pty
from run_sys_caps import ensure_alpine_riscv64


CONTAINER_SHIM_C = r"""#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/wait.h>
#include <unistd.h>

static char child_stack[1024 * 1024];

struct child_cfg {
    const char *hostname;
    const char *cgroup_procs;
    char **argv;
};

static int child_fn(void *arg) {
    struct child_cfg *cfg = (struct child_cfg *)arg;
    int fd = open(cfg->cgroup_procs, O_WRONLY);
    assert(fd >= 0);
    char pidbuf[32];
    int n = snprintf(pidbuf, sizeof(pidbuf), "%d\n", getpid());
    assert(write(fd, pidbuf, (size_t)n) == n);
    close(fd);

    assert(sethostname(cfg->hostname, strlen(cfg->hostname)) == 0);
    assert(mount(NULL, "/", NULL, MS_REC | MS_PRIVATE, NULL) == 0);
    assert(mount("proc", "/proc", "proc", 0, NULL) == 0);

    char hn[64] = {0};
    assert(gethostname(hn, sizeof(hn)) == 0);
    printf("CONT pid=%d host=%s\n", getpid(), hn);
    fflush(stdout);

    execv(cfg->argv[0], cfg->argv);
    perror("execv");
    return 127;
}

int main(int argc, char **argv) {
    if (argc < 4) return 2;
    struct child_cfg cfg = {
        .hostname = argv[1],
        .cgroup_procs = argv[2],
        .argv = &argv[3],
    };
    int flags = CLONE_NEWPID | CLONE_NEWUTS | CLONE_NEWNS | CLONE_NEWIPC | SIGCHLD;
    pid_t p = clone(child_fn, child_stack + sizeof(child_stack), flags, &cfg);
    assert(p > 0);
    int st = 0;
    assert(waitpid(p, &st, 0) == p);
    return WIFEXITED(st) ? WEXITSTATUS(st) : 1;
}
"""

EXPORTER_GO = r"""package main
import (
	"fmt"
	"net/http"
	"os"
)
func main() {
	addr := os.Args[1]
	node := os.Args[2]
	http.HandleFunc("/metrics", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/plain; version=0.0.4")
		fmt.Fprintf(w, "# HELP xirang_node_up Node health\n# TYPE xirang_node_up gauge\nxirang_node_up{node=%q} 1\n", node)
		fmt.Fprintf(w, "# HELP xirang_node_cpu_ops_total Completed ops\n# TYPE xirang_node_cpu_ops_total counter\nxirang_node_cpu_ops_total{node=%q} 42\n", node)
	})
	if err := http.ListenAndServe(addr, nil); err != nil {
		panic(err)
	}
}
"""


def ensure_prometheus_riscv64(cache: pathlib.Path) -> pathlib.Path:
    cache.mkdir(parents=True, exist_ok=True)
    bin_path = cache / "prometheus"
    if bin_path.exists() and bin_path.stat().st_size > 0:
        return bin_path
    headers = {"User-Agent": "OpenXiRang-Verify/1.0"}
    tok = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    url = None
    name = "prometheus-3.9.1.linux-riscv64.tar.gz"
    try:
        req = urllib.request.Request(
            "https://api.github.com/repos/prometheus/prometheus/releases/latest",
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            rel = json.loads(resp.read().decode("utf-8"))
        asset = next(
            (a for a in rel.get("assets", []) if a["name"].endswith("linux-riscv64.tar.gz")),
            None,
        )
        if asset is not None:
            url = asset["browser_download_url"]
            name = asset["name"]
    except Exception:
        pass
    if url is None:
        url = f"https://github.com/prometheus/prometheus/releases/download/v3.9.1/{name}"
    tgz = download(url, cache / name, timeout=120)
    with tarfile.open(tgz, "r:gz") as tf:
        for m in tf.getmembers():
            if m.name.endswith("/prometheus"):
                with tf.extractfile(m) as src, open(bin_path, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                break
    assert bin_path.exists(), "prometheus binary missing in tarball"
    bin_path.chmod(0o755)
    return bin_path


def main() -> int:
    vmlinuz, tar_root = ensure_alpine_riscv64(pathlib.Path("/tmp/os-cache/alpine-riscv64"))
    prom_bin = ensure_prometheus_riscv64(pathlib.Path("/tmp/os-cache/prometheus"))

    work = ROOT / "build/containers_p8s"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    rootfs = work / "rootfs"
    rootfs.mkdir()
    with tarfile.open(tar_root, "r:gz") as tf:
        tf.extractall(rootfs, filter="tar")

    bin_dir = rootfs / "usr/local/bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(prom_bin, bin_dir / "prometheus")
    (bin_dir / "prometheus").chmod(0o755)

    shim_src = work / "container_shim.c"
    shim_src.write_text(CONTAINER_SHIM_C, encoding="utf-8")
    subprocess.run([
        "riscv64-linux-gnu-gcc", "-static", "-O2", "-Wall",
        str(shim_src), "-o", str(bin_dir / "container_shim"),
    ], check=True)

    exp_src = work / "xr_exporter.go"
    exp_src.write_text(EXPORTER_GO, encoding="utf-8")
    env = os.environ.copy()
    env["GOOS"] = "linux"
    env["GOARCH"] = "riscv64"
    env["CGO_ENABLED"] = "0"
    subprocess.run(
        ["go", "build", "-o", str(bin_dir / "xr_exporter"), str(exp_src)],
        env=env, check=True,
    )

    prom_cfg = work / "prometheus.yml"
    prom_cfg.write_text("""global:
  scrape_interval: 1s
  evaluation_interval: 1s
scrape_configs:
  - job_name: 'xirang-cluster'
    static_configs:
      - targets: ['127.0.0.1:9101']
        labels:
          node: 'node-a'
      - targets: ['127.0.0.1:9102']
        labels:
          node: 'node-b'
""", encoding="utf-8")
    (rootfs / "etc/prometheus").mkdir(parents=True, exist_ok=True)
    shutil.copy2(prom_cfg, rootfs / "etc/prometheus/prometheus.yml")

    init_script = """#!/bin/busybox sh
set -eu
trap '/bin/busybox poweroff -f' EXIT
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
/bin/busybox mount -t tmpfs tmpfs /tmp

ip link set lo up
mkdir -p /sys/fs/cgroup /tmp/prom_data
/bin/busybox mount -t cgroup2 none /sys/fs/cgroup
echo "+cpu +memory +pids" > /sys/fs/cgroup/cgroup.subtree_control || true

mkdir -p /sys/fs/cgroup/cg_a /sys/fs/cgroup/cg_b
echo 67108864 > /sys/fs/cgroup/cg_a/memory.max
echo 67108864 > /sys/fs/cgroup/cg_b/memory.max
echo "50000 100000" > /sys/fs/cgroup/cg_a/cpu.max 2>/dev/null || true
echo "50000 100000" > /sys/fs/cgroup/cg_b/cpu.max 2>/dev/null || true

/usr/local/bin/container_shim node-a /sys/fs/cgroup/cg_a/cgroup.procs /usr/local/bin/xr_exporter 127.0.0.1:9101 node-a &
PID_A=$!
/usr/local/bin/container_shim node-b /sys/fs/cgroup/cg_b/cgroup.procs /usr/local/bin/xr_exporter 127.0.0.1:9102 node-b &
PID_B=$!

i=0
while [ "$i" -lt 20 ]; do
  if /bin/busybox wget -q -O - http://127.0.0.1:9101/metrics | grep -q "xirang_node_up" && \
     /bin/busybox wget -q -O - http://127.0.0.1:9102/metrics | grep -q "xirang_node_up"; then
    break
  fi
  sleep 0.5
  i=$((i + 1))
done

MEM_A=$(cat /sys/fs/cgroup/cg_a/memory.current)
MEM_B=$(cat /sys/fs/cgroup/cg_b/memory.current)
echo "CGROUP_MEM a=$MEM_A b=$MEM_B"
[ "$MEM_A" -gt 0 ] && [ "$MEM_B" -gt 0 ]
echo "CONTAINERS_2CGROUP_PASS"

/usr/local/bin/prometheus \
  --config.file=/etc/prometheus/prometheus.yml \
  --storage.tsdb.path=/tmp/prom_data \
  --web.listen-address=127.0.0.1:9090 >/tmp/prom.log 2>&1 &
PROM_PID=$!

j=0
OK=0
while [ "$j" -lt 30 ]; do
  if /bin/busybox wget -q -O /tmp/q_up.json "http://127.0.0.1:9090/api/v1/query?query=count(up%3D%3D1)" 2>/dev/null; then
    if grep -q '"2"' /tmp/q_up.json; then
      OK=1
      break
    fi
  fi
  sleep 1
  j=$((j + 1))
done
cat /tmp/q_up.json || true
[ "$OK" -eq 1 ]

/bin/busybox wget -q -O /tmp/q_sum.json "http://127.0.0.1:9090/api/v1/query?query=sum(xirang_node_cpu_ops_total)"
cat /tmp/q_sum.json
grep -q '"84"' /tmp/q_sum.json

/bin/busybox wget -q -O /tmp/q_fed.txt "http://127.0.0.1:9090/federate?match%5B%5D=%7Bjob%3D%22xirang-cluster%22%7D"
grep -q 'node-a' /tmp/q_fed.txt
grep -q 'node-b' /tmp/q_fed.txt
echo "P8S_DISTRIBUTED_CLUSTER_PASS"

kill "$PROM_PID" "$PID_A" "$PID_B" 2>/dev/null || true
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

    _, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-smp", "4", "-m", "512M",
        "-nographic", "-bios", "default",
        "-kernel", str(vmlinuz), "-initrd", str(initrd),
        "-append", "console=ttyS0 earlycon=sbi rdinit=/init panic=-1",
    ], timeout=180)

    for tok in (
        "CONT pid=1 host=node-a",
        "CONT pid=1 host=node-b",
        "CONTAINERS_2CGROUP_PASS",
        "P8S_DISTRIBUTED_CLUSTER_PASS",
    ):
        assert tok in out, f"Missing {tok!r} in containers_p8s output"
    print("[containers_p8s] CONTAINERS_2CGROUP + P8S_DISTRIBUTED_CLUSTER PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
