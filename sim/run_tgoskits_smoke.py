#!/usr/bin/env python3
"""Lightweight zero-rootfs smoke suite for upstream rcore-os/tgoskits (ArceOS task-ipi + AxVM vcpu_runtime)."""
import os
import pathlib
import shutil
import subprocess
import sys


def main() -> int:
    cache_root = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
    tg_dir = cache_root / "tgoskits"
    if not (tg_dir / "Cargo.toml").exists():
        shutil.rmtree(tg_dir, ignore_errors=True)
        tg_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "git", "clone", "--depth=1",
            "https://github.com/rcore-os/tgoskits.git", str(tg_dir),
        ], check=True)

    target_dir = cache_root / "tgoskits_target"
    env = os.environ.copy()
    env["CARGO_PROFILE_DEV_DEBUG"] = "0"
    env["CARGO_TARGET_DIR"] = str(target_dir)
    cargo_bin = str(pathlib.Path.home() / ".cargo/bin")
    env["PATH"] = f"{cargo_bin}:{env.get('PATH', '')}"

    # 1. ArceOS SMP task-ipi smoke (1/1 case, no heavy rootfs download)
    subprocess.run([
        "cargo", "xtask", "arceos", "test", "qemu",
        "--arch", "riscv64",
        "--test-group", "rust",
        "--test-case", "task-ipi",
    ], cwd=tg_dir, env=env, check=True)

    # 2. AxVisor/AxVM RISC-V H-ext vcpu_runtime smoke (4/4 cases, no heavy rootfs download)
    subprocess.run([
        "cargo", "xtask", "ktest", "qemu",
        "-p", "axvm",
        "--test", "vcpu_runtime",
        "--arch", "riscv64",
        "--config", "components/virtualization/axvm/tests/vcpu-runtime/riscv64/build.toml",
        "--qemu-config", "components/virtualization/axvm/tests/vcpu-runtime/riscv64/qemu.toml",
    ], cwd=tg_dir, env=env, check=True)

    print("[TGOSKits] TGOSKITS_ARCEOS_AXVM_SMOKE_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
