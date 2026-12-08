#!/usr/bin/env python3
"""Verify Zephyr RTOS (qemu_riscv32) build & boot."""
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty


def main() -> int:
    os.environ["PATH"] = f"{pathlib.Path.home() / '.local/bin'}:{os.environ.get('PATH', '')}"
    cache = pathlib.Path("/tmp/os-cache/zephyr-ws")
    cache.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--break-system-packages", "west", "pyelftools", "pyyaml", "packaging"], check=True)
    if not (cache / "zephyr/.git").exists():
        shutil.rmtree(cache, ignore_errors=True)
        cache.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--depth=1", "https://github.com/zephyrproject-rtos/zephyr.git", str(cache / "zephyr")], check=True)
        subprocess.run(["west", "init", "-l", str(cache / "zephyr")], check=True)
    env = os.environ.copy()
    env["ZEPHYR_TOOLCHAIN_VARIANT"] = "cross-compile"
    gcc_path = shutil.which("riscv64-unknown-elf-gcc")
    assert gcc_path, "riscv64-unknown-elf-gcc not found"
    env["CROSS_COMPILE"] = gcc_path[:-3]
    env["TOOLCHAIN_HOME"] = str(pathlib.Path(gcc_path).parent.parent)
    build_dir = ROOT / "build/zephyr"
    subprocess.run([
        "west", "build", "-p", "always", "-b", "qemu_riscv32",
        "-d", str(build_dir), str(cache / "zephyr/samples/synchronization"),
        "--", "-DCONFIG_MINIMAL_LIBC=y",
    ], cwd=cache, env=env, check=True)
    elf = build_dir / "zephyr/zephyr.elf"

    def interact(fd: int, data: bytes, st: dict) -> bool:
        return b"thread_a: Hello World" in data and b"thread_b: Hello World" in data

    _, out = run_pty(["qemu-system-riscv32", "-M", "virt", "-nographic", "-bios", "none", "-kernel", str(elf)], timeout=45, interact=interact)
    assert "thread_a: Hello World" in out and "thread_b: Hello World" in out
    print("[Zephyr] ZEPHYR_RTOS_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
