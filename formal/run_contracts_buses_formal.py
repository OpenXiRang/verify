#!/usr/bin/env python3
"""Run all 18 repo-local unbounded SymbiYosys (mode prove) proofs across L1/L2 contracts and L3a/L3b buses/fabrics, plus 5 real DUT Verilog mutations."""
from __future__ import annotations
from pathlib import Path

import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

REPOS = pathlib.Path.home() / "xr/repos"
BASE_BPATH = [
    REPOS / "xrabi/hwsrc",
    REPOS / "xrchan/hwsrc",
    REPOS / "xrmath/hwsrc",
    REPOS / "xrtrust/hwsrc",
    REPOS / "xrphy/hwsrc",
    REPOS / "xrphy/hwsrc/pcs",
    REPOS / "xrphy/hwsrc/link",
    REPOS / "xrphy/hwsrc/pma",
    REPOS / "xrphy/hwsrc/dsp",
    REPOS / "amba/hwsrc",
    REPOS / "tilelink/hwsrc",
    REPOS / "wishbone/hwsrc",
    REPOS / "avalon/hwsrc",
    REPOS / "obi/hwsrc",
    REPOS / "xbar/hwsrc",
    REPOS / "bridge/hwsrc",
    REPOS / "noc/hwsrc",
    REPOS / "busprobe/hwsrc",
    REPOS / "ucie/hwsrc",
]

TARGETS = [
    ("xrabi", "formal/xrabi.sby"),
    ("xrchan", "formal/xrchan.sby"),
    ("xrmath", "formal/xrmath.sby"),
    ("xrtrust", "formal/xrtrust.sby"),
    ("xrphy", "formal/xrphy.sby"),
    ("xrphy", "formal/serdes_pcs.sby"),
    ("xrphy", "formal/serdes_adpma.sby"),
    ("xrphy", "formal/serdes_eq_bert.sby"),
    ("amba", "formal/amba.sby"),
    ("tilelink", "formal/tilelink.sby"),
    ("wishbone", "formal/wishbone.sby"),
    ("avalon", "formal/avalon.sby"),
    ("obi", "formal/obi.sby"),
    ("xbar", "formal/xbar.sby"),
    ("bridge", "formal/bridge.sby"),
    ("noc", "formal/noc.sby"),
    ("busprobe", "formal/busprobe.sby"),
    ("ucie", "formal/ucie.sby"),
]

# 5 cross-layer real compiled DUT Verilog mutations (L1 contract, L2 phy, L3a bus, L3b xbar & noc)
MUTATIONS = [
    (
        "xrabi/formal/xrabi.sby",
        "build/mkXrabiFormalTop.v",
        "(rvfiRdX0Data_rdAddr == 5'd0) ? 32'd0 : rvfiRdX0Data_rdVal ;",
        "rvfiRdX0Data_rdVal ;",
    ),
    (
        "xrphy/formal/xrphy.sby",
        "build/mkXrphyFormalTop.v",
        "assign dut_latchedEn$D_IN = en_e || en_scanEn ;",
        "assign dut_latchedEn$D_IN = en_e ;",
    ),
    (
        "amba/formal/amba.sby",
        "build/mkAmbaFormalTop.v",
        "assign apbSlverr = sl_rdataW$whas && apbReq_paddr != 8'd0 ;",
        "assign apbSlverr = 1'd0 ;",
    ),
    (
        "xbar/formal/xbar.sby",
        "build/mkXbarFormalTop.v",
        "assign hit0 = hit0_a < 8'd16 ;",
        "assign hit0 = 1'd1 ;",
    ),
    (
        "noc/formal/noc.sby",
        "build/mkNocFormalTop.v",
        "assign vcCohBase = 4'd4 ;",
        "assign vcCohBase = 4'd0 ;",
    ),
]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("GHCRTS", None)
    extra = [str(Path.home() / p) for p in ("tools/oss-cad-suite/bin", "tools/bsc/bin", "xr/xirang/.venv/bin") if (Path.home() / p).is_dir()]
    env["PATH"] = ":".join(extra + [env.get("PATH", "")])
    return env


def _ensure_bsc_verilog(fdir: pathlib.Path, sby_path: pathlib.Path, work: pathlib.Path, env: dict[str, str]) -> None:
    sby_txt = sby_path.read_text(encoding="utf-8")
    matches = re.findall(r"(build/)?(mk\w+)\.v", sby_txt)
    if not matches:
        return
    bsvs = sorted(fdir.glob("*.bsv"))
    if not bsvs:
        return
    bpath_parts = [str(fdir), *(str(p) for p in BASE_BPATH if p.is_dir())]
    pkg_dir = fdir.parent
    if (pkg_dir / "regmap.yaml").is_file() and (ran := shutil.which("ran", path=env["PATH"])):
        gdir = work / "gen"
        gdir.mkdir(parents=True, exist_ok=True)
        ws = work / "gen_ws"
        ws.mkdir(parents=True, exist_ok=True)
        for p in BASE_BPATH:
            if p.parent.is_dir() and not (ws / p.parent.name).exists():
                (ws / p.parent.name).symlink_to(p.parent)
        subprocess.run([ran, "-p", str(ws), "gen", pkg_dir.name, "-o", str(gdir)], env=env, capture_output=True, text=True, check=False)
        for sub in ("hw", "hwsrc"):
            if (gdir / sub).is_dir():
                bpath_parts.insert(0, str(gdir / sub))
    bpath = ":".join([*bpath_parts, "+"])
    for prefix, top in dict.fromkeys(matches):
        out_dir = (work / "build") if prefix else work
        out_dir.mkdir(parents=True, exist_ok=True)
        out_v = out_dir / f"{top}.v"
        if out_v.is_file():
            continue
        if (fdir / prefix / f"{top}.v").is_file():
            shutil.copy2(fdir / prefix / f"{top}.v", out_v)
            continue
        target_bsv = next((b for b in bsvs if f"module {top}" in b.read_text(errors="ignore")), bsvs[0])
        res = subprocess.run(
            ["bsc", "+RTS", "-K512m", "-RTS", "-u", "-verilog", "-bdir", str(out_dir), "-vdir", str(out_dir),
             "-info-dir", str(out_dir), "-p", bpath, "-g", top, str(target_bsv)],
            cwd=fdir, env=env, capture_output=True, text=True, timeout=180,
        )
        if res.returncode != 0 or not out_v.is_file():
            raise RuntimeError(f"bsc codegen failed for {sby_path} ({top}):\n{(res.stdout + res.stderr)[-1200:]}")


def _copy_bsc_prims(sby_name: str, work: pathlib.Path, env: dict[str, str]) -> None:
    bsc_bin = shutil.which("bsc", path=env["PATH"])
    if bsc_bin and (work / "build").is_dir():
        lib_v = pathlib.Path(bsc_bin).resolve().parent.parent / "lib/Verilog"
        all_v = "\n".join(p.read_text(errors="ignore") for p in (work / "build").glob("*.v"))
        sby_txt = (work / sby_name).read_text(encoding="utf-8")
        extra_reads = []
        extra_files = []
        for prim in ("SizedFIFO.v", "FIFO2.v", "FIFO1.v", "FIFOL1.v", "Counter.v", "RegFile.v", "RegFileLoad.v", "BRAM1.v", "BRAM2.v"):
            mod = prim[:-2]
            if (re.search(rf"\b{mod}\b", all_v) or prim in sby_txt) and (lib_v / prim).is_file():
                if not (work / "build" / prim).is_file():
                    shutil.copy2(lib_v / prim, work / "build" / prim)
                if prim not in sby_txt:
                    extra_reads.append(f"read -formal build/{prim}")
                    extra_files.append(f"build/{prim}")
        if extra_reads:
            sby_txt = sby_txt.replace("[script]\n", "[script]\n" + "\n".join(extra_reads) + "\n", 1)
            sby_txt = sby_txt.replace("[files]\n", "[files]\n" + "\n".join(extra_files) + "\n", 1)
            (work / sby_name).write_text(sby_txt, encoding="utf-8", newline="\n")


def _copy_formal_dir(fdir: pathlib.Path, work: pathlib.Path) -> None:
    for item in fdir.iterdir():
        if item.is_file() and item.suffix in (".sby", ".sv", ".v", ".bsv", ".bs"):
            shutil.copy2(item, work / item.name)
    if (fdir / "build").is_dir():
        (work / "build").mkdir(parents=True, exist_ok=True)
        for v in (fdir / "build").glob("*.v"):
            shutil.copy2(v, work / "build" / v.name)


def _run_sby_one(repo: str, rel_sby: str, env: dict[str, str]) -> tuple[bool, str]:
    sby_src = REPOS / repo / rel_sby
    if not sby_src.is_file():
        return False, f"missing {sby_src}"
    if not re.search(r"^\s*mode\s+prove\b", sby_src.read_text(encoding="utf-8"), re.M):
        return False, f"{repo}/{rel_sby} must use unbounded 'mode prove'"
    fdir = sby_src.parent
    with tempfile.TemporaryDirectory(prefix=f"xr_cb_{repo}_") as td:
        work = pathlib.Path(td)
        _copy_formal_dir(fdir, work)
        _ensure_bsc_verilog(fdir, sby_src, work, env)
        _copy_bsc_prims(sby_src.name, work, env)
        res = subprocess.run(["sby", "-f", sby_src.name], cwd=work, env=env, capture_output=True, text=True, timeout=240)
        ok = res.returncode == 0 and "DONE (PASS" in res.stdout
        return ok, (res.stdout + res.stderr)[-1200:]


def _run_mutation(repo_sby: str, rtl_file: str, old: str, new: str, env: dict[str, str]) -> str:
    repo, rel = repo_sby.split("/", 1)
    sby_src = REPOS / repo / rel
    fdir = sby_src.parent
    with tempfile.TemporaryDirectory(prefix=f"xr_cb_mut_{repo}_") as td:
        work = pathlib.Path(td)
        _copy_formal_dir(fdir, work)
        _ensure_bsc_verilog(fdir, sby_src, work, env)
        _copy_bsc_prims(sby_src.name, work, env)
        target = work / rtl_file
        assert target.is_file(), f"Missing compiled DUT RTL {target}"
        txt = target.read_text(encoding="utf-8")
        assert old in txt, f"DUT RTL mutation pattern not found in {repo_sby} -> {rtl_file}"
        target.write_text(txt.replace(old, new, 1), encoding="utf-8", newline="\n")
        res = subprocess.run(["sby", "-f", sby_src.name], cwd=work, env=env, capture_output=True, text=True, timeout=180)
        assert res.returncode != 0 and ("FAIL" in res.stdout or "ERROR" in res.stdout), (
            f"MUTATION SURVIVED for {repo_sby} ({rtl_file}): rc={res.returncode}\n{res.stdout[-600:]}"
        )
        return f"KILLED(rc={res.returncode}, dut={rtl_file})"


def main() -> int:
    env = _env()
    assert shutil.which("sby", path=env["PATH"]), "Missing sby"
    assert shutil.which("bsc", path=env["PATH"]), "Missing bsc"
    passed = 0
    for repo, rel in TARGETS:
        ok, tail = _run_sby_one(repo, rel, env)
        print(f"[CB-FORMAL] {repo}/{rel}: {'PASS' if ok else 'FAIL'}", flush=True)
        if not ok:
            print(tail, file=sys.stderr)
            return 1
        passed += 1
    for repo_sby, rtl_file, old, new in MUTATIONS:
        verdict = _run_mutation(repo_sby, rtl_file, old, new, env)
        print(f"[CB-MUTATE] {repo_sby}: {verdict}", flush=True)
    print(f"CONTRACTS_BUSES_FORMAL_PASS ({passed}/{len(TARGETS)}, mutations={len(MUTATIONS)}/{len(MUTATIONS)})", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
