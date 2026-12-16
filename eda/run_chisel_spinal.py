#!/usr/bin/env python3
"""Run Chisel (scalafmt + mima + chiseltest Verilator + btormc formal) and SpinalHDL (scalafmt + Verilator + SBY formal)."""
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent


def run(cmd, cwd):
    print(f"$ {' '.join(cmd)} (cwd={cwd.name})")
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.stdout:
        print(r.stdout.rstrip())
    if r.stderr:
        print(r.stderr.rstrip(), file=sys.stderr)
    if r.returncode != 0:
        raise AssertionError(f"Command failed rc={r.returncode}: {' '.join(cmd)}")


def main() -> int:
    in_ci = os.environ.get("CI", "").lower() == "true"
    for tool in ["sbt", "verilator", "btormc", "sby"]:
        if not shutil.which(tool):
            if in_ci:
                raise RuntimeError(f"Required tool '{tool}' not found in PATH")
            print(f"chisel_spinal: '{tool}' not installed locally; skipping local run (CI will run full suite)")
            return 0

    run(["sbt", "-batch", "scalafmtCheckAll", "mimaReportBinaryIssues", "test"], ROOT / "chisel_proj")
    run(["sbt", "-batch", "scalafmtCheckAll", "test"], ROOT / "spinal_proj")
    print("chisel_spinal: ALL PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
