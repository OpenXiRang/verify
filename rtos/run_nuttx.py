#!/usr/bin/env python3
"""Build and boot Apache NuttX (rv-virt:nsh64) on QEMU 10.2.1 virt."""
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty

# Pin latest stable release; master HEAD broke rv-virt:nsh64 <setjmp.h> include resolution.
NUTTX_TAG = "nuttx-13.1.1"


def ensure_repo(repo_url: str, dst: pathlib.Path) -> None:
    if (dst / ".git").exists():
        cur = subprocess.run(
            ["git", "-C", str(dst), "describe", "--tags", "--exact-match", "HEAD"],
            capture_output=True, text=True,
        ).stdout.strip()
        if cur == NUTTX_TAG:
            return
        shutil.rmtree(dst)
    subprocess.run(
        ["git", "clone", "--depth=1", "--branch", NUTTX_TAG, repo_url, str(dst)],
        check=True,
    )


def main() -> int:
    cache = pathlib.Path("/tmp/os-cache/nuttx")
    nuttx = cache / "nuttx"
    apps = cache / "apps"
    cache.mkdir(parents=True, exist_ok=True)
    ensure_repo("https://github.com/apache/nuttx.git", nuttx)
    ensure_repo("https://github.com/apache/nuttx-apps.git", apps)

    # Ensure kconfig-conf (or kconfiglib) and genromfs are available
    env = os.environ.copy()
    local_bin = pathlib.Path("/tmp/os-cache/root/usr/bin")
    local_lib = pathlib.Path("/tmp/os-cache/root/usr/lib/x86_64-linux-gnu")
    if local_bin.exists():
        env["PATH"] = f"{local_bin}:{env.get('PATH', '')}"
        env["LD_LIBRARY_PATH"] = f"{local_lib}:{env.get('LD_LIBRARY_PATH', '')}"
    if not shutil.which("kconfig-conf", path=env["PATH"]):
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--break-system-packages", "kconfiglib"], check=True)

    subprocess.run(["./tools/configure.sh", "-l", "rv-virt:nsh64"], cwd=nuttx, env=env, check=True)
    subprocess.run(["make", f"-j{os.cpu_count() or 4}"], cwd=nuttx, env=env, check=True)
    elf = nuttx / "nuttx"
    assert elf.exists()

    def interact(fd: int, data: bytes, st: dict) -> bool:
        if st["step"] == 0 and b"nsh>" in data:
            os.write(fd, b"uname -a\nps\nfree\necho NUTTX_RTOS_PASS\n")
            st["step"] = 1
        elif st["step"] == 1 and b"\nNUTTX_RTOS_PASS" in data:
            return True
        return False

    _, out = run_pty(["qemu-system-riscv64", "-M", "virt", "-nographic", "-bios", "none", "-kernel", str(elf)], timeout=60, interact=interact)
    assert "NuttX" in out and "NUTTX_RTOS_PASS" in out, out
    print("[NuttX] NUTTX_RTOS_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
