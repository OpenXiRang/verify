#!/usr/bin/env python3
"""Run unbounded SymbiYosys (mode prove) + 5-core real RTL mutation kills across ipcoh and all 5 ISA cores."""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

def _resolve_repos() -> pathlib.Path:
    if os.environ.get("XR_REPOS"):
        return pathlib.Path(os.environ["XR_REPOS"])
    cand = pathlib.Path(__file__).resolve().parents[2]
    if (cand / "ipcoh").is_dir():
        return cand
    return pathlib.Path.home() / "xr/repos"


REPOS = _resolve_repos()
TARGETS = [
    ("ipcoh", "packages/cohdir/formal", "coh_prove.sby"),
    ("rvcore", "formal/superset", "rvcore_superset.sby"),
    ("aacore", "formal", "aacore.sby"),
    ("lacore", "formal", "lacore.sby"),
    ("mpcore", "formal", "mpcore.sby"),
    ("xxcore", "formal", "xxcore.sby"),
]

MUTANTS = [
    (
        "rvcore",
        "formal/superset",
        "rvcore_superset.sby",
        "rtl/RvSupersetCore.sv",
        "assign io_cfiCause = ((ssMismatch || lpMismatch) ? 6'h12 : 6'h0);",
        "assign io_cfiCause = 6'h0;",
    ),
    (
        "aacore",
        "formal",
        "aacore.sby",
        "rtl/AaCoreTile.sv",
        "  assign io_ptwValid = st == 2'h1;",
        "  assign io_ptwValid = 1'b1;",
    ),
    (
        "lacore",
        "formal",
        "lacore.sby",
        "rtl/LaCoreTile.sv",
        "  assign io_ptwValid = st == 2'h1;",
        "  assign io_ptwValid = 1'b1;",
    ),
    (
        "mpcore",
        "formal",
        "mpcore.sby",
        "rtl/MpCoreTile.sv",
        "  assign io_ptwValid = st == 2'h1;",
        "  assign io_ptwValid = 1'b1;",
    ),
    (
        "xxcore",
        "formal",
        "xxcore.sby",
        "rtl/XxCoreTile.sv",
        "  assign io_ptwValid = st == 2'h1;",
        "  assign io_ptwValid = 1'b1;",
    ),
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
        sby_path = fdir / sby_name
        assert sby_path.is_file(), f"Missing formal suite: {sby_path}"
        sby_txt = sby_path.read_text(encoding="utf-8")
        if "mode prove" not in sby_txt:
            print(f"[FORMAL] {repo}/{sby_name}: FAIL (must use unbounded 'mode prove')", file=sys.stderr)
            return 1
        cleanup_dir = None
        if repo == "ipcoh" and not (fdir / "build/mkCohdirFormalTop.v").is_file():
            bsc_bin = pathlib.Path.home() / "tools/bsc/bin"
            env_b = env.copy()
            if bsc_bin.is_dir():
                env_b["PATH"] = f"{bsc_bin}:{env_b.get('PATH', '')}"
            assert shutil.which("bsc", path=env_b["PATH"]), "bsc missing for ipcoh/coh_prove.sby codegen"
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
        wd = pathlib.Path(tempfile.gettempdir()) / f"verify_sby_{repo}"
        if wd.exists():
            shutil.rmtree(wd)
        try:
            res = subprocess.run(["sby", "-d", str(wd), "-f", sby_name], cwd=fdir, env=env, capture_output=True, text=True, timeout=300)
        finally:
            shutil.rmtree(wd, ignore_errors=True)
            if cleanup_dir is not None:
                shutil.rmtree(cleanup_dir, ignore_errors=True)
        ok = res.returncode == 0 and "PASS" in (res.stdout + res.stderr)
        print(f"[PROVE] {repo}/{sby_name}: rc={res.returncode} pass={ok}", flush=True)
        if not ok:
            print((res.stdout + res.stderr)[-800:])
            return 1
        ran += 1

    assert ran == len(TARGETS), f"Expected {len(TARGETS)} formal proves, ran {ran}"

    killed = 0
    expected = 0
    for repo, sub, sby_name, rtl_rel, old, new in MUTANTS:
        repo_dir = REPOS / repo
        assert (repo_dir / sub / sby_name).is_file(), f"Missing mutant target: {repo_dir / sub / sby_name}"
        expected += 1
        tmp = pathlib.Path(tempfile.mkdtemp(prefix=f"verify_mut_{repo}_"))
        wd = pathlib.Path(tempfile.gettempdir()) / f"verify_sby_mut_{repo}"
        try:
            shutil.copytree(repo_dir / "formal", tmp / "formal")
            shutil.copytree(repo_dir / "rtl", tmp / "rtl")
            target = tmp / rtl_rel
            src = target.read_text(encoding="utf-8")
            assert old in src, f"Mutant {repo}: pattern not found in {rtl_rel}"
            target.write_text(src.replace(old, new, 1), encoding="utf-8", newline="\n")
            if wd.exists():
                shutil.rmtree(wd)
            mres = subprocess.run(
                ["sby", "-d", str(wd), "-f", sby_name],
                cwd=tmp / sub, env=env, capture_output=True, text=True, timeout=180,
            )
            if mres.returncode == 0:
                print(f"[MUTANT SURVIVED] {repo}/{rtl_rel} unexpectedly passed!", file=sys.stderr)
                return 1
            print(f"[MUTANT KILLED] {repo}/{rtl_rel}: rc={mres.returncode}", flush=True)
            killed += 1
        finally:
            shutil.rmtree(wd, ignore_errors=True)
            shutil.rmtree(tmp, ignore_errors=True)

    assert killed == len(MUTANTS) and expected == len(MUTANTS), f"Expected {len(MUTANTS)} mutant kills, got {killed}/{expected}"
    print(f"COMMERCIAL_CORES_FORMAL_ALL_PASS ({ran}/{len(TARGETS)} prove, {killed}/{expected} mutants killed)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
