#!/usr/bin/env python3
"""Run SymbiYosys formal proofs across ipcoh and all 5 commercial-grade ISA cores."""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

REPOS = pathlib.Path.home() / "xr/repos"
TARGETS = [
    ("ipcoh", "packages/cohdir/formal", "coh_prove.sby"),
    ("rvcore", "formal/superset", "rvcore_superset.sby"),
    ("aacore", "formal", "aacore.sby"),
    ("lacore", "formal", "lacore.sby"),
    ("mpcore", "formal", "mpcore.sby"),
    ("xxcore", "formal", "xxcore.sby"),
]


def main() -> int:
    env = os.environ.copy()
    oss = pathlib.Path.home() / "tools/oss-cad-suite/bin"
    if oss.is_dir():
        env["PATH"] = f"{oss}:{env.get('PATH', '')}"
    if not shutil.which("sby", path=env["PATH"]):
        print("MISSING sby", file=sys.stderr)
        return 1
    ran = 0
    for repo, sub, sby_name in TARGETS:
        fdir = REPOS / repo / sub
        if not (fdir / sby_name).is_file():
            print(f"[SKIP] {repo}/{sub}/{sby_name} not present locally")
            continue
        cleanup_dir = None
        if repo == "ipcoh" and not (fdir / "build/mkCohdirFormalTop.v").is_file():
            bsc_bin = pathlib.Path.home() / "tools/bsc/bin"
            env_b = env.copy()
            if bsc_bin.is_dir():
                env_b["PATH"] = f"{bsc_bin}:{env_b.get('PATH', '')}"
            if not shutil.which("bsc", path=env_b["PATH"]):
                print("[SKIP] ipcoh/coh_prove.sby (bsc missing for codegen)")
                continue
            bdir = fdir / "build"
            bdir.mkdir(exist_ok=True)
            cleanup_dir = bdir
            bpath = f"{REPOS}/ipcoh/packages/cohdir/hwsrc:{REPOS}/xrabi/hwsrc:{REPOS}/xrmath/hwsrc:+"
            br = subprocess.run(
                ["bsc", "+RTS", "-K512m", "-RTS", "-verilog", "-u", "-vdir", str(bdir), "-bdir", str(bdir),
                 "-info-dir", str(bdir), "-p", bpath, "-g", "mkCohdirFormalTop", "CohdirFormalTop.bsv"],
                cwd=fdir, env=env_b, capture_output=True, text=True, timeout=180,
            )
            if br.returncode != 0:
                print(f"[FORMAL] ipcoh bsc codegen FAIL: {(br.stdout + br.stderr)[-600:]}")
                shutil.rmtree(cleanup_dir, ignore_errors=True)
                return 1
        wd = pathlib.Path("/tmp") / f"verify_sby_{repo}"
        if wd.exists():
            shutil.rmtree(wd)
        res = subprocess.run(["sby", "-d", str(wd), "-f", sby_name], cwd=fdir, env=env, capture_output=True, text=True, timeout=300)
        shutil.rmtree(wd, ignore_errors=True)
        if cleanup_dir is not None:
            shutil.rmtree(cleanup_dir, ignore_errors=True)
        ok = res.returncode == 0 and "PASS" in (res.stdout + res.stderr)
        print(f"[FORMAL] {repo}/{sby_name}: rc={res.returncode} pass={ok}", flush=True)
        if not ok:
            print((res.stdout + res.stderr)[-800:])
            return 1
        ran += 1
    assert ran > 0, "No formal targets found"
    print(f"COMMERCIAL_CORES_FORMAL_ALL_PASS ({ran}/{len(TARGETS)})", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
