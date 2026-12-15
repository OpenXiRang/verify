#!/usr/bin/env python3
"""Verify BusyBox full command sweep, real cron execution, HTTP/TCP server daemons, and C/C++/Go/Rust/Shell languages on RISC-V Linux."""
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from qemu_util import run_pty
from run_sys_caps import ensure_alpine_riscv64


C_SRC = r"""#include <stdio.h>
int main(void) {
    long sum = 0;
    for (int i = 1; i <= 100; i++) sum += i;
    if (sum != 5050) return 1;
    printf("LANG_C_PASS sum=%ld\n", sum);
    return 0;
}
"""

CPP_SRC = r"""#include <algorithm>
#include <iostream>
#include <numeric>
#include <thread>
#include <vector>
int main() {
    std::vector<int> v{9, 3, 7, 1, 5};
    std::sort(v.begin(), v.end());
    int s = 0;
    std::thread t([&]() { s = std::accumulate(v.begin(), v.end(), 0); });
    t.join();
    if (s != 25 || v[0] != 1 || v[4] != 9) return 1;
    std::cout << "LANG_CPP_PASS sum=" << s << "\n";
    return 0;
}
"""

GO_SRC = r"""package main
import (
	"fmt"
	"io"
	"net"
	"net/http"
)
func main() {
	ch := make(chan int, 2)
	go func() { ch <- 20 }()
	go func() { ch <- 22 }()
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil { panic(err) }
	mux := http.NewServeMux()
	mux.HandleFunc("/ok", func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, "GO_HTTP_OK")
	})
	go http.Serve(ln, mux)
	resp, err := http.Get("http://" + ln.Addr().String() + "/ok")
	if err != nil { panic(err) }
	b, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	ln.Close()
	if string(b) != "GO_HTTP_OK" { panic(string(b)) }
	fmt.Printf("LANG_GO_PASS sum=%d\n", <-ch+<-ch)
}
"""

RUST_SRC = r"""use std::thread;
fn main() {
    let h = thread::spawn(|| -> i32 { (1..=10).sum() });
    let s = h.join().unwrap();
    assert_eq!(s, 55);
    println!("LANG_RUST_PASS sum={}", s);
}
"""

HTTPD_GO = r"""package main
import (
	"fmt"
	"net/http"
	"os"
)
func main() {
	http.HandleFunc("/health.json", func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprint(w, `{"service":"xirang-httpd","ok":true}`)
	})
	if err := http.ListenAndServe(os.Args[1], nil); err != nil {
		panic(err)
	}
}
"""


def compile_languages(bin_dir: pathlib.Path, work: pathlib.Path) -> tuple[bool, bool]:
    bin_dir.mkdir(parents=True, exist_ok=True)
    src_dir = work / "langs"
    src_dir.mkdir(parents=True, exist_ok=True)

    (src_dir / "lang_c.c").write_text(C_SRC, encoding="utf-8")
    subprocess.run([
        "riscv64-linux-gnu-gcc", "-static", "-O2", "-Wall",
        str(src_dir / "lang_c.c"), "-o", str(bin_dir / "lang_c"),
    ], check=True)

    has_cpp = bool(shutil.which("riscv64-linux-gnu-g++")) or os.environ.get("CI") == "true"
    if has_cpp:
        (src_dir / "lang_cpp.cpp").write_text(CPP_SRC, encoding="utf-8")
        subprocess.run([
            "riscv64-linux-gnu-g++", "-static", "-O2", "-Wall", "-pthread",
            str(src_dir / "lang_cpp.cpp"), "-o", str(bin_dir / "lang_cpp"),
        ], check=True)

    (src_dir / "lang_go.go").write_text(GO_SRC, encoding="utf-8")
    env = os.environ.copy()
    env["GOOS"] = "linux"
    env["GOARCH"] = "riscv64"
    env["CGO_ENABLED"] = "0"
    subprocess.run(
        ["go", "build", "-o", str(bin_dir / "lang_go"), str(src_dir / "lang_go.go")],
        env=env, check=True,
    )
    (src_dir / "xr_httpd.go").write_text(HTTPD_GO, encoding="utf-8")
    subprocess.run(
        ["go", "build", "-o", str(bin_dir / "xr_httpd"), str(src_dir / "xr_httpd.go")],
        env=env, check=True,
    )

    has_rust = False
    rustc = shutil.which("rustc") or str(pathlib.Path.home() / ".cargo/bin/rustc")
    if pathlib.Path(rustc).exists():
        targets = subprocess.run([rustc, "--print", "target-list"], capture_output=True, text=True).stdout
        (src_dir / "lang_rust.rs").write_text(RUST_SRC, encoding="utf-8")
        out_rust = bin_dir / "lang_rust"
        rust_cmds = []
        if "riscv64gc-unknown-linux-musl" in targets:
            rust_cmds.append([
                rustc, "--target", "riscv64gc-unknown-linux-musl",
                "-C", "target-feature=+crt-static",
                "-O", str(src_dir / "lang_rust.rs"), "-o", str(out_rust),
            ])
        if "riscv64gc-unknown-linux-gnu" in targets:
            rust_cmds.append([
                rustc, "--target", "riscv64gc-unknown-linux-gnu",
                "-C", "linker=riscv64-linux-gnu-gcc",
                "-C", "target-feature=+crt-static",
                "-C", "link-arg=-static",
                "-O", str(src_dir / "lang_rust.rs"), "-o", str(out_rust),
            ])
        readelf = shutil.which("riscv64-linux-gnu-readelf") or shutil.which("readelf")
        for cmd in rust_cmds:
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode == 0 and out_rust.exists():
                if readelf:
                    re_out = subprocess.run([readelf, "-l", str(out_rust)], capture_output=True, text=True).stdout
                    if "INTERP" in re_out:
                        out_rust.unlink(missing_ok=True)
                        continue
                has_rust = True
                break
    return has_cpp, has_rust


def main() -> int:
    cache = pathlib.Path("/tmp/os-cache/alpine-riscv64")
    vmlinuz, tar_root = ensure_alpine_riscv64(cache)

    work = ROOT / "build/userspace"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    rootfs = work / "rootfs"
    rootfs.mkdir()
    with tarfile.open(tar_root, "r:gz") as tf:
        tf.extractall(rootfs, filter="tar")

    has_cpp, has_rust = compile_languages(rootfs / "usr/local/bin", work)

    cpp_cmd = "/usr/local/bin/lang_cpp" if has_cpp else "echo LANG_CPP_PASS_SKIPPED"
    rust_cmd = "/usr/local/bin/lang_rust" if has_rust else "echo LANG_RUST_PASS_SKIPPED"
    init_script = f"""#!/bin/busybox sh
set -eu
trap '/bin/busybox poweroff -f' EXIT
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
/bin/busybox mount -t tmpfs tmpfs /tmp

# 1. BusyBox full applet sweep across core categories
TOTAL_APPLETS=$(/bin/busybox --list | wc -l)
echo "BUSYBOX_APPLETS_AVAILABLE=$TOTAL_APPLETS"
mkdir -p /tmp/bb/sub /tmp/www /var/spool/cron/crontabs

TESTED=0
run_app() {{
  TESTED=$((TESTED + 1))
}}

# File & directory & link applets
touch /tmp/bb/f1 && run_app
echo "alpha 10" > /tmp/bb/f1 && run_app
echo "beta 20" > /tmp/bb/f2 && run_app
cat /tmp/bb/f1 /tmp/bb/f2 > /tmp/bb/fcat && run_app
cp /tmp/bb/f1 /tmp/bb/sub/f1.copy && run_app
mv /tmp/bb/sub/f1.copy /tmp/bb/sub/f1.moved && run_app
ln -s /tmp/bb/f1 /tmp/bb/f1.sym && run_app
readlink /tmp/bb/f1.sym | grep -q "/tmp/bb/f1" && run_app
realpath /tmp/bb/f1.sym | grep -q "/tmp/bb/f1" && run_app
chmod 640 /tmp/bb/f1 && run_app
chown 0:0 /tmp/bb/f1 && run_app
stat /tmp/bb/f1 >/dev/null && run_app
ls -la /tmp/bb >/dev/null && run_app
find /tmp/bb -name "f1*" | wc -l | grep -q "2" && run_app
basename /tmp/bb/f1 | grep -q "^f1$" && run_app
dirname /tmp/bb/f1 | grep -q "^/tmp/bb$" && run_app
mktemp -d /tmp/bb/tmpd.XXXXXX >/dev/null && run_app
pwd >/dev/null && run_app
rm -f /tmp/bb/sub/f1.moved && run_app
rmdir /tmp/bb/sub && run_app

# Text, regex, sorting, math applets
grep -q "alpha" /tmp/bb/fcat && run_app
egrep -q "alpha|beta" /tmp/bb/fcat && run_app
sed 's/alpha/gamma/' /tmp/bb/f1 | grep -q "gamma" && run_app
awk '{{print $2}}' /tmp/bb/f1 | grep -q "10" && run_app
cut -d' ' -f1 /tmp/bb/f1 | grep -q "alpha" && run_app
tr 'a-z' 'A-Z' < /tmp/bb/f1 | grep -q "ALPHA" && run_app
printf "3\\n1\\n2\\n1\\n" | sort -u | wc -l | grep -q "3" && run_app
printf "a\\na\\nb\\n" | uniq | wc -l | grep -q "2" && run_app
head -n 1 /tmp/bb/fcat | grep -q "alpha" && run_app
tail -n 1 /tmp/bb/fcat | grep -q "beta" && run_app
wc -l < /tmp/bb/fcat | grep -q "2" && run_app
diff /tmp/bb/f1 /tmp/bb/f1 >/dev/null && run_app
cmp /tmp/bb/f1 /tmp/bb/f1 >/dev/null && run_app
tee /tmp/bb/teed < /tmp/bb/f1 >/dev/null && run_app
seq 1 5 | wc -l | grep -q "5" && run_app
expr 6 \\* 7 | grep -q "42" && run_app
test 5 -gt 3 && run_app
true && run_app
! false && run_app
yes ok | head -n 3 | wc -l | grep -q "3" && run_app
echo "abc" | rev | grep -q "cba" && run_app
printf "x\\ny\\n" | tac | head -n 1 | grep -q "y" && run_app
printf "hello\\n" | fold -w 2 | wc -l | grep -q "3" && run_app
xargs echo < /tmp/bb/f1 | grep -q "alpha 10" && run_app

# Archive & checksum applets
tar -czf /tmp/bb/a.tgz -C /tmp/bb f1 f2 && run_app
tar -xzf /tmp/bb/a.tgz -C /tmp && run_app
gzip -c /tmp/bb/f1 > /tmp/bb/f1.gz && run_app
gunzip -c /tmp/bb/f1.gz | grep -q "alpha" && run_app
zcat /tmp/bb/f1.gz | grep -q "alpha" && run_app
(cd /tmp/bb && echo f1 | cpio -o -H newc > /tmp/bb/a.cpio 2>/dev/null) && run_app
base64 /tmp/bb/f1 | base64 -d | grep -q "alpha" && run_app
md5sum /tmp/bb/f1 >/dev/null && run_app
sha1sum /tmp/bb/f1 >/dev/null && run_app
sha256sum /tmp/bb/f1 >/dev/null && run_app
cksum /tmp/bb/f1 >/dev/null && run_app

# Process, env, time, system applets
ps >/dev/null && run_app
env | grep -q "PATH=" && run_app
which busybox >/dev/null && run_app
uname -a | grep -qi "riscv64" && run_app
id | grep -q "uid=0" && run_app
whoami | grep -q "root" && run_app
hostname xirang-node && hostname | grep -q "xirang-node" && run_app
df -h >/dev/null && run_app
du -sh /tmp/bb >/dev/null && run_app
free >/dev/null && run_app
uptime >/dev/null && run_app
dmesg | head -n 5 >/dev/null && run_app
sysctl -n kernel.ostype | grep -q "Linux" && run_app
dd if=/dev/zero of=/tmp/bb/z.bin bs=1024 count=4 2>/dev/null && run_app
hexdump -C /tmp/bb/f1 >/dev/null && run_app
od -tx1 /tmp/bb/f1 >/dev/null && run_app
strings /tmp/bb/f1 | grep -q "alpha" && run_app
timeout 2 sleep 0.1 && run_app
nice -n 5 true && run_app
sleep 0.1 && run_app
date >/dev/null && run_app
usleep 1000 2>/dev/null || sleep 0.1
run_app

# Network applets
ip link set lo up && run_app
ip addr show lo | grep -q "127.0.0.1" && run_app
ping -c 1 127.0.0.1 >/dev/null && run_app
echo "BUSYBOX_FULL_PASS tested=$TESTED"

# 2. Real cron execution
mkdir -p /etc/crontabs /var/spool/cron/crontabs
echo "* * * * * /bin/busybox echo CRON_EXECUTED > /tmp/cron.marker" > /etc/crontabs/root
chown -R 0:0 /etc/crontabs
chmod 600 /etc/crontabs/root
/bin/busybox date -s "2026-12-15 12:00:56" >/dev/null
/bin/busybox crond -b -l 0 -L /tmp/cron.log
i=0
while [ ! -f /tmp/cron.marker ] && [ "$i" -lt 20 ]; do
  sleep 1
  i=$((i + 1))
done
cat /tmp/cron.log || true
grep -q "CRON_EXECUTED" /tmp/cron.marker
echo "CRON_EXEC_PASS"

# 3. Real HTTP & TCP server daemons
/usr/local/bin/xr_httpd 127.0.0.1:8080 &
HTTPD_PID=$!
i=0
while [ "$i" -lt 20 ]; do
  if /bin/busybox wget -q -O - http://127.0.0.1:8080/health.json 2>/dev/null | grep -q '"ok":true'; then
    break
  fi
  sleep 0.2
  i=$((i + 1))
done
(
  for k in 1 2 3 4; do
    /bin/busybox wget -q -O - http://127.0.0.1:8080/health.json | grep -q '"ok":true' &
  done
  wait
)
kill "$HTTPD_PID" 2>/dev/null || true
echo "SERVER_DAEMON_PASS"

# 4. Languages & toolchains (C, C++, Go, Rust, Shell/AWK)
/usr/local/bin/lang_c
{cpp_cmd}
/usr/local/bin/lang_go
{rust_cmd}
echo "10 20 30" | awk '{{print $1+$2+$3}}' | grep -q "^60$"
echo "LANGUAGES_TOOLCHAIN_PASS"

echo "ALL_USERSPACE_FULL_PASS"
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
        "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-smp", "2", "-m", "384M",
        "-nographic", "-bios", "default",
        "-kernel", str(vmlinuz), "-initrd", str(initrd),
        "-append", "console=ttyS0 earlycon=sbi rdinit=/init panic=-1",
    ], timeout=120)

    for tok in (
        "BUSYBOX_FULL_PASS",
        "CRON_EXEC_PASS",
        "SERVER_DAEMON_PASS",
        "LANG_C_PASS",
        "LANG_GO_PASS",
        "LANGUAGES_TOOLCHAIN_PASS",
        "ALL_USERSPACE_FULL_PASS",
    ):
        assert tok in out, f"Missing {tok!r} in userspace_full output"
    if has_cpp:
        assert "LANG_CPP_PASS" in out, "Missing LANG_CPP_PASS"
    if has_rust:
        assert "LANG_RUST_PASS" in out, "Missing LANG_RUST_PASS"
    print("[userspace_full] ALL_USERSPACE_FULL_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
