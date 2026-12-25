#!/usr/bin/env python3
"""Validate uniform ECOS mpc-frame / MPW designs/soc_mcu/ packages across pdksky130, pdkihp130, and pdkics55."""
from __future__ import annotations
from pathlib import Path

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import yaml

PDK_SPECS = {
    "pdksky130": {"pdk_id": "sky130hd", "io_cell": "sky130_ef_io__gpiov2_pad_wrapped", "idcode": "10520130"},
    "pdkihp130": {"pdk_id": "ihp-sg13g2", "io_cell": "sg13g2_IOPadInOut30mA", "idcode": "10520131"},
    "pdkics55": {"pdk_id": "ics55", "io_cell": "IC055L_GPIO3P3V", "idcode": "10520055"},
}


def _find_repo(name: str) -> pathlib.Path:
    for cand in (pathlib.Path(__file__).resolve().parents[2] / name, pathlib.Path.home() / "xr/repos" / name):
        if cand.is_dir():
            return cand
    raise FileNotFoundError(f"Repository {name} not found")


def _tool_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("GHCRTS", None)
    extra = [str(Path.home() / p) for p in ("tools/oss-cad-suite/bin", "tools/bsc/bin", ".local/bin") if (Path.home() / p).is_dir()]
    env["PATH"] = ":".join(extra + [env.get("PATH", "")])
    return env


def _check_padring_sso(padring_sv: pathlib.Path, expected_cell: str) -> dict[str, dict[str, float]]:
    txt = padring_sv.read_text(encoding="utf-8")
    assert expected_cell in txt, f"{padring_sv}: missing native IO cell {expected_cell}"
    by_side: dict[str, dict[str, int]] = {}
    pat = re.compile(r"slot\s+(north|south|east|west):\s+(\S+)\s+\((\w+),")
    for m in pat.finditer(txt):
        side, _name, direction = m.group(1), m.group(2), m.group(3)
        st = by_side.setdefault(side, {"power": 0, "ground": 0, "out": 0})
        if direction == "power":
            st["power"] += 1
        elif direction == "ground":
            st["ground"] += 1
        elif direction in ("output", "bidir"):
            st["out"] += 1
    ratios: dict[str, dict[str, float]] = {}
    for side in ("north", "south", "east", "west"):
        st = by_side.get(side, {"power": 0, "ground": 0, "out": 0})
        assert st["out"] > 0, f"{padring_sv}: side {side} has no outputs"
        rp = st["power"] / st["out"]
        rg = st["ground"] / st["out"]
        assert rp >= 0.25 and rg >= 0.25, f"{padring_sv}: XR-PAD-001 SSO fail on {side}: vdd={rp:.2f} vss={rg:.2f}"
        ratios[side] = {"vdd_ratio": round(rp, 3), "vss_ratio": round(rg, 3)}
    return ratios


def _check_upf(upf_path: pathlib.Path) -> None:
    txt = upf_path.read_text(encoding="utf-8")
    for tok in ("create_power_domain PD_AON", "create_power_domain PD_SW", "set_isolation ISO_SW_TO_AON", "set_level_shifter LS_CORE_TO_IO"):
        assert tok in txt, f"{upf_path}: XR-PWR-001 missing '{tok}'"


def _check_receipt(rcpt_path: pathlib.Path, pdk_id: str) -> None:
    d = yaml.safe_load(rcpt_path.read_text(encoding="utf-8"))
    assert d.get("platform") == pdk_id, f"{rcpt_path}: platform mismatch"
    assert int(d.get("io_limit", 999)) <= 73, f"{rcpt_path}: io_limit > 73"
    assert int(d.get("frame_io_width", 0)) == 66, f"{rcpt_path}: frame_io_width != 66"
    assert int(d.get("max_single_file_mb", 999)) <= 100, f"{rcpt_path}: max_single_file_mb > 100"
    if "klayout_drc_violations" in d:
        assert int(d["klayout_drc_violations"]) == 0, f"{rcpt_path}: DRC != 0"
    if "drc_violations" in d:
        assert int(d["drc_violations"]) == 0, f"{rcpt_path}: DRC != 0"
    if "lvs_open" in d and "lvs_short" in d:
        assert int(d["lvs_open"]) == 0 and int(d["lvs_short"]) == 0, f"{rcpt_path}: LVS open/short != 0"
    if "setup_tns_ns" in d:
        assert float(d["setup_tns_ns"]) == 0.0, f"{rcpt_path}: setup TNS != 0"
    if "hold_tns_ns" in d:
        assert float(d["hold_tns_ns"]) == 0.0, f"{rcpt_path}: hold TNS != 0"
    if "gds_bytes" in d and d["gds_bytes"] is not None:
        assert int(d["gds_bytes"]) <= 100 * 1024 * 1024, f"{rcpt_path}: GDS > 100 MiB"


def _run_sim_and_synth(pkg_dir: pathlib.Path, spec: dict, tmp: pathlib.Path, env: dict[str, str], name: str) -> dict:
    rtl_u = pkg_dir / "rtl/SocMcuMpw.sv"
    rtl_f = pkg_dir / "rtl/FrameSocMcuMpw.sv"
    tb_u = pkg_dir / "tests/SocMcuMpwTb.sv"
    tb_f = pkg_dir / "tests/FrameSocMcuMpwTb.sv"

    if shutil.which("verilator", path=env["PATH"]):
        subprocess.run(["verilator", "--lint-only", "-Wall", "--top-module", "SocMcuMpw", str(rtl_u)], env=env, check=True, capture_output=True)
        subprocess.run(["verilator", "--lint-only", "-Wall", "--top-module", "FrameSocMcuMpw", str(rtl_u), str(rtl_f)], env=env, check=True, capture_output=True)

    cells_u = cells_f = None
    if shutil.which("yosys", path=env["PATH"]):
        ru = subprocess.run(["yosys", "-p", f"read_verilog -sv {rtl_u}; synth -top SocMcuMpw; stat"], env=env, check=True, text=True, capture_output=True)
        rf = subprocess.run(["yosys", "-p", f"read_verilog -sv {rtl_u} {rtl_f}; synth -top FrameSocMcuMpw; stat"], env=env, check=True, text=True, capture_output=True)
        mu = re.findall(r"(\d+)\s+cells\s*$", ru.stdout, re.M)
        mf = re.findall(r"(\d+)\s+cells\s*$", rf.stdout, re.M)
        cells_u = int(mu[-1]) if mu else None
        cells_f = int(mf[-1]) if mf else None

    u_vvp = tmp / f"{name}_unit.vvp"
    f_vvp = tmp / f"{name}_frame.vvp"
    subprocess.run(["iverilog", "-g2012", "-o", str(u_vvp), str(rtl_u), str(tb_u)], env=env, check=True)
    uo = subprocess.run(["vvp", str(u_vvp)], env=env, check=True, text=True, capture_output=True).stdout
    assert f"SOC_MCU_MPW_UNIT_PASS idcode={spec['idcode']}" in uo, uo

    subprocess.run(["iverilog", "-g2012", "-o", str(f_vvp), str(rtl_u), str(rtl_f), str(tb_f)], env=env, check=True)
    fo = subprocess.run(["vvp", str(f_vvp)], env=env, check=True, text=True, capture_output=True).stdout
    assert "SOC_MCU_MPW_FRAME_PASS" in fo, fo
    return {"cells_mpw": cells_u, "cells_frame": cells_f, "unit_tb": "PASS", "frame_tb": "PASS"}


def _run_negative_mutation(pkg_dir: pathlib.Path, tmp: pathlib.Path, env: dict[str, str]) -> str:
    """Mutate FrameSocMcuMpw reset release io_oe == 0 -> 1 and prove FrameSocMcuMpwTb catches it."""
    rtl_u = pkg_dir / "rtl/SocMcuMpw.sv"
    mut_f = tmp / "FrameSocMcuMpw_mut.sv"
    orig = (pkg_dir / "rtl/FrameSocMcuMpw.sv").read_text(encoding="utf-8")
    target = "assign io_oe  = reset ? 66'b0 : drv_oe;"
    assert target in orig
    mut_f.write_text(orig.replace(target, "assign io_oe  = reset ? 66'h1 : drv_oe;", 1), encoding="utf-8")
    vvp = tmp / "frame_mut.vvp"
    subprocess.run(["iverilog", "-g2012", "-o", str(vvp), str(rtl_u), str(mut_f), str(pkg_dir / "tests/FrameSocMcuMpwTb.sv")], env=env, check=True)
    r = subprocess.run(["vvp", str(vvp)], env=env, text=True, capture_output=True)
    assert r.returncode != 0 and "FAIL_FRAME_RESET_OE" in (r.stdout + r.stderr), f"Mutation survived: rc={r.returncode} {r.stdout}"
    return "FAIL_FRAME_RESET_OE"



def _check_thesis_pkg(pkg_dir: pathlib.Path, spec: dict, tmp: pathlib.Path, env: dict[str, str], repo: str, do_mut: bool) -> tuple[dict, str | None]:
    dj = json.loads((pkg_dir / "design.json").read_text(encoding="utf-8"))
    sj = json.loads((pkg_dir / "spec.json").read_text(encoding="utf-8"))
    assert dj["platform"] == spec["pdk_id"] and dj["io_width"] == 66 and sj["io_limit"] <= 73
    assert sj["max_single_file_mb"] <= 100
    upf_txt = (pkg_dir / "constraints/soc_thesis.upf").read_text(encoding="utf-8")
    for tok in ("create_power_domain PD_TOP", "create_power_domain PD_CORE", "set_isolation iso_core"):
        assert tok in upf_txt, f"{pkg_dir}/constraints/soc_thesis.upf: missing '{tok}'"
    rcpt = yaml.safe_load((pkg_dir / "signoff_receipt.yaml").read_text(encoding="utf-8"))
    assert rcpt.get("platform") == spec["pdk_id"]
    assert int(rcpt.get("klayout_drc_violations", -1)) == 0
    if "klayout_lvs_status" in rcpt:
        assert rcpt["klayout_lvs_status"] == "match"
    if "lvs_violations" in rcpt:
        assert int(rcpt["lvs_violations"]) == 0
    for k, v in rcpt.get("sta_corners", {}).items():
        if isinstance(v, dict):
            assert float(v.get("tns_ns", 0.0)) == 0.0, (repo, k, v)
    rtl_u = pkg_dir / "rtl/SocThesisMpw.sv"
    rtl_f = pkg_dir / "rtl/FrameSocThesisMpw.sv"
    tb_u = pkg_dir / "tests/SocThesisMpwTb.sv"
    tb_f = pkg_dir / "tests/FrameSocThesisMpwTb.sv"
    if shutil.which("verilator", path=env["PATH"]):
        subprocess.run(["verilator", "--lint-only", "-Wall", "--top-module", "SocThesisMpw", str(rtl_u)], env=env, check=True, capture_output=True)
        subprocess.run(["verilator", "--lint-only", "-Wall", "--top-module", "FrameSocThesisMpw", str(rtl_u), str(rtl_f)], env=env, check=True, capture_output=True)
    cells_u = cells_f = None
    if shutil.which("yosys", path=env["PATH"]):
        ru = subprocess.run(["yosys", "-p", f"read_verilog -sv {rtl_u}; synth -top SocThesisMpw; stat"], env=env, check=True, text=True, capture_output=True)
        rf = subprocess.run(["yosys", "-p", f"read_verilog -sv {rtl_u} {rtl_f}; synth -top FrameSocThesisMpw; stat"], env=env, check=True, text=True, capture_output=True)
        mu = re.findall(r"(\d+)\s+cells\s*$", ru.stdout, re.M)
        mf = re.findall(r"(\d+)\s+cells\s*$", rf.stdout, re.M)
        cells_u = int(mu[-1]) if mu else None
        cells_f = int(mf[-1]) if mf else None
    u_vvp = tmp / f"{repo}_thesis_unit.vvp"
    f_vvp = tmp / f"{repo}_thesis_frame.vvp"
    subprocess.run(["iverilog", "-g2012", "-o", str(u_vvp), str(rtl_u), str(tb_u)], env=env, check=True)
    uo = subprocess.run(["vvp", str(u_vvp)], env=env, check=True, text=True, capture_output=True).stdout
    assert "PASS SocThesisMpwTb" in uo, uo
    subprocess.run(["iverilog", "-g2012", "-o", str(f_vvp), str(rtl_u), str(rtl_f), str(tb_f)], env=env, check=True)
    fo = subprocess.run(["vvp", str(f_vvp)], env=env, check=True, text=True, capture_output=True).stdout
    assert "PASS FrameSocThesisMpwTb" in fo, fo
    mut = None
    if do_mut:
        mut_f = tmp / "FrameSocThesisMpw_mut.sv"
        orig = rtl_f.read_text(encoding="utf-8")
        target = "assign io_oe = rst_n ? 66'h3_FFFF_FFFF_FFFF_FFFF : 66'd0;"
        assert target in orig
        mut_f.write_text(orig.replace(target, "assign io_oe = rst_n ? 66'h3_FFFF_FFFF_FFFF_FFFF : 66'd1;", 1), encoding="utf-8")
        mvvp = tmp / "thesis_frame_mut.vvp"
        subprocess.run(["iverilog", "-g2012", "-o", str(mvvp), str(rtl_u), str(mut_f), str(tb_f)], env=env, check=True)
        r = subprocess.run(["vvp", str(mvvp)], env=env, text=True, capture_output=True)
        assert r.returncode != 0 and "Frame reset io_oe nonzero" in (r.stdout + r.stderr), f"Thesis mutation survived: {r.returncode} {r.stdout}"
        mut = "Frame reset io_oe nonzero"
    return {"cells_thesis": cells_u, "cells_thesis_frame": cells_f, "unit_tb": "PASS", "frame_tb": "PASS"}, mut


def main() -> int:
    env = _tool_env()
    summary = {}
    with tempfile.TemporaryDirectory(prefix="xr_mpw3_") as td:
        tmp = pathlib.Path(td)
        mut_caught = None
        for repo, spec in PDK_SPECS.items():
            pkg_dir = _find_repo(repo) / "designs/soc_mcu"
            assert pkg_dir.is_dir(), f"Missing {pkg_dir}"
            dj = json.loads((pkg_dir / "design.json").read_text(encoding="utf-8"))
            sj = json.loads((pkg_dir / "spec.json").read_text(encoding="utf-8"))
            assert dj["pdk"] == spec["pdk_id"] and dj["io_width"] == 66 and dj["io_limit"] <= 73
            assert sj["max_single_file_mb"] <= 100 and sj["io_limit"] <= 73
            sso = _check_padring_sso(pkg_dir / "padring/soc_mcu_padring.sv", spec["io_cell"])
            _check_upf(pkg_dir / "constraints/soc_mcu.upf")
            _check_receipt(pkg_dir / "signoff_receipt.yaml", spec["pdk_id"])
            sim = _run_sim_and_synth(pkg_dir, spec, tmp, env, repo)
            if mut_caught is None:
                mut_caught = _run_negative_mutation(pkg_dir, tmp, env)
            summary[repo] = {"pdk": spec["pdk_id"], "sso": sso, **sim}
            print(f"[MPW-3PDK] {repo} ({spec['pdk_id']}): cells={sim['cells_mpw']}/{sim['cells_frame']} unit=PASS frame=PASS", flush=True)
        thesis_summary = {}
        thesis_mut = None
        for repo, spec in PDK_SPECS.items():
            tdir = _find_repo(repo) / "designs/soc_thesis"
            assert tdir.is_dir(), f"Missing {tdir}"
            ts, tm = _check_thesis_pkg(tdir, spec, tmp, env, repo, thesis_mut is None)
            if tm is not None:
                thesis_mut = tm
            thesis_summary[repo] = {"pdk": spec["pdk_id"], **ts}
            print(f"[THESIS-3PDK] {repo} ({spec['pdk_id']}): cells={ts['cells_thesis']}/{ts['cells_thesis_frame']} unit=PASS frame=PASS", flush=True)
    print(json.dumps({"mpw_3pdk": summary, "negative_mutation_caught": mut_caught, "thesis_3pdk": thesis_summary, "thesis_mutation_caught": thesis_mut}, indent=2))
    print("MPW_3PDK_ALL_PASS (3/3 + 3/3 thesis)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
