#!/usr/bin/env python3
"""Build real upstream Rust Embassy async no_std RTOS app for riscv32imac and run on QEMU virt."""
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_pty


def main() -> int:
    app_dir = ROOT / "rtos/embassy_app"
    env = os.environ.copy()
    cargo = shutil.which("cargo") or str(pathlib.Path.home() / ".cargo/bin/cargo")
    env["PATH"] = f"{pathlib.Path(cargo).parent}:{env.get('PATH', '')}"
    env["RUSTFLAGS"] = "-C link-arg=-Tmemory.x"

    subprocess.run(
        [cargo, "build", "--release", "--target", "riscv32imac-unknown-none-elf"],
        cwd=app_dir, env=env, check=True,
    )
    elf = app_dir / "target/riscv32imac-unknown-none-elf/release/embassy_app"
    assert elf.exists(), f"Missing Embassy ELF at {elf}"

    _, out = run_pty([
        "qemu-system-riscv32", "-M", "virt", "-m", "32M",
        "-nographic", "-bios", "none", "-kernel", str(elf),
    ], timeout=45)
    assert "EMBASSY_ASYNC_RTOS_PASS sum=150" in out, f"Embassy failed:\n{out}"
    print("[Embassy] EMBASSY_ASYNC_RTOS_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
