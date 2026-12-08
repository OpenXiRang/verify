#!/usr/bin/env python3
"""Run VHDL-2008 self-checking testbench on both GHDL and NVC."""
import os
import pathlib
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
WORK = HERE.parent / "build/vhdl"
if WORK.exists():
    shutil.rmtree(WORK)
WORK.mkdir(parents=True)

ENV = os.environ.copy()
ENV["PATH"] = f"{pathlib.Path.home() / 'tools/oss-cad-suite/bin'}:{ENV.get('PATH', '')}"

ghdl = shutil.which("ghdl", path=ENV["PATH"])
nvc = shutil.which("nvc", path=ENV["PATH"])
assert ghdl, "ghdl not found"
assert nvc, "nvc not found"

# 1. GHDL
gdir = WORK / "ghdl"
gdir.mkdir()
subprocess.run([ghdl, "-a", "--std=08", str(HERE / "crc32_axil.vhd"), str(HERE / "tb_crc32_axil.vhd")], cwd=gdir, env=ENV, check=True)
subprocess.run([ghdl, "-e", "--std=08", "tb_crc32_axil"], cwd=gdir, env=ENV, check=True)
gp = subprocess.run([ghdl, "-r", "--std=08", "tb_crc32_axil"], cwd=gdir, env=ENV, capture_output=True, text=True, check=True)
assert "VHDL_CRC32_PASS" in gp.stdout + gp.stderr, gp.stdout + gp.stderr
print("[GHDL] VHDL_CRC32_PASS", flush=True)

# 2. NVC
ndir = WORK / "nvc"
ndir.mkdir()
subprocess.run([nvc, "--std=2008", "-a", str(HERE / "crc32_axil.vhd"), str(HERE / "tb_crc32_axil.vhd")], cwd=ndir, env=ENV, check=True)
subprocess.run([nvc, "--std=2008", "-e", "tb_crc32_axil"], cwd=ndir, env=ENV, check=True)
np = subprocess.run([nvc, "--std=2008", "-r", "tb_crc32_axil"], cwd=ndir, env=ENV, capture_output=True, text=True, check=True)
assert "VHDL_CRC32_PASS" in np.stdout + np.stderr, np.stdout + np.stderr
print("[NVC] VHDL_CRC32_PASS", flush=True)
