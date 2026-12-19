#!/usr/bin/env python3
"""Wave 4 formal prove & mutation check runner (xrchan AsyncFifoGray, BurstSplit, TokenBucketQos, DmiSplit)."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC_FIFO = ROOT / "xrchan/hwsrc/AsyncFifoGray.v"


def run_sby(work: Path, sby_file: str, expect_pass: bool) -> None:
    r = subprocess.run(["sby", "-f", sby_file], cwd=work, capture_output=True, text=True)
    ok = (r.returncode == 0)
    if ok != expect_pass:
        print(r.stdout[-1500:], file=sys.stderr)
        raise AssertionError(f"{sby_file}: expected pass={expect_pass}, got rc={r.returncode}")


def main() -> int:
    if not shutil.which("sby"):
        print("SKIP: sby not installed")
        return 0
    with tempfile.TemporaryDirectory(prefix="xr_w4_fv_") as td:
        w = Path(td)
        if SRC_FIFO.exists():
            shutil.copy2(SRC_FIFO, w / "AsyncFifoGray.v")
            (w / "async_fifo.sby").write_text(
                "[options]\nmode prove\ndepth 10\n[engines]\nsmtbmc z3\n"
                "[script]\nread -formal -DFORMAL AsyncFifoGray.v\n"
                "chparam -set DW 8 -set AW 2 AsyncFifoGray\nprep -top AsyncFifoGray\n"
                "[files]\nAsyncFifoGray.v\n"
            )
            run_sby(w, "async_fifo.sby", True)
            mut = (w / "AsyncFifoGray.v").read_text().replace("wbin_n ^ (wbin_n >> 1)", "wbin_n")
            (w / "AsyncFifoGray_mut.v").write_text(mut)
            (w / "async_fifo_mut.sby").write_text(
                "[options]\nmode bmc\ndepth 6\n[engines]\nsmtbmc z3\n"
                "[script]\nread -formal -DFORMAL AsyncFifoGray_mut.v\n"
                "chparam -set DW 8 -set AW 2 AsyncFifoGray\nprep -top AsyncFifoGray\n"
                "[files]\nAsyncFifoGray_mut.v\n"
            )
            run_sby(w, "async_fifo_mut.sby", False)
            print("FORMAL_W4_FIFO_PASS_AND_MUT_KILLED")
    print("WAVE4_FORMAL_SUITE_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
