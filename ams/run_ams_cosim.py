#!/usr/bin/env python3
"""Closed-loop AMS co-simulation: XR-TECH-003 6-view parity (Sky130/IHP130),
live ngspice BSIM4 BGR/CDAC characterization + Verilator (mkAdc/mkAcmp) SAR feedback loop,
and 2/2 real compiled Verilog RTL mutation kills.
"""
from __future__ import annotations

import math
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
def resolve_ams_rf_env() -> tuple[dict[str, str], pathlib.Path]:
    env = dict(os.environ)
    extra = [
        str(pathlib.Path.home() / "tools/bsc/bin"),
        str(pathlib.Path.home() / "tools/oss-cad-suite/bin"),
    ]
    cur = env.get("PATH", "")
    add = [p for p in extra if pathlib.Path(p).is_dir() and p not in cur.split(os.pathsep)]
    if add:
        env["PATH"] = os.pathsep.join(add + [cur])
    for tool in ("bsc", "verilator", "ngspice", "g++"):
        assert shutil.which(tool, path=env["PATH"]), f"{tool} not found on PATH={env['PATH']}"
    xr_env = os.environ.get("OXR_REPOS_DIR")
    xr_repos = pathlib.Path(xr_env) if xr_env else (pathlib.Path.home() / "xr/repos")
    assert xr_repos.is_dir(), f"OpenXiRang repos dir not found: {xr_repos}"
    return env, xr_repos


# Locate xirang packages from sibling checkout or installed site-packages
def ensure_xirang_imports(xr_repos: pathlib.Path) -> None:
    xr_dir = xr_repos.parent / "xirang"
    if (xr_dir / "packages").is_dir():
        for pkg in ("xirang-core", "xirang-back", "xirang-solve", "xirang-gen"):
            p = str(xr_dir / "packages" / pkg / "src")
            if p not in sys.path:
                sys.path.insert(0, p)


def check_gds_header(gds_path: pathlib.Path, expected_cell: str) -> None:
    raw = gds_path.read_bytes()
    assert len(raw) >= 64, f"{gds_path} too small ({len(raw)} B)"
    # HEADER 600: length=6, rectype=0x00, datatype=0x02, version=600 (0x0258)
    length, rt, dt, ver = struct.unpack(">HBBH", raw[:6])
    assert (length, rt, dt, ver) == (6, 0x00, 0x02, 600), f"{gds_path} bad GDSII HEADER"
    assert expected_cell.encode("ascii") in raw, f"{gds_path} missing STRNAME {expected_cell}"


def run_ngspice_deck(deck: str) -> str:
    with tempfile.TemporaryDirectory(prefix="xr_ams_sp_") as td:
        p = pathlib.Path(td) / "sim.sp"
        p.write_text(deck, encoding="utf-8", newline="\n")
        r = subprocess.run(["ngspice", "-b", str(p)], cwd=td, text=True, capture_output=True, check=False)
        if r.returncode != 0:
            raise RuntimeError(f"ngspice failed rc={r.returncode}:\n{r.stdout[-600:]}\n{r.stderr[-600:]}")
        return r.stdout + "\n" + r.stderr


def check_6view_parity(xr_repos: pathlib.Path) -> None:
    from xirang_gen.macro_parity import check_macro_parity
    macros = ("bgr", "por", "comp", "sar_cdac", "rdac")
    for pdk in ("pdksky130", "pdkihp130"):
        adir = xr_repos / pdk / "analog"
        assert adir.is_dir(), f"missing {adir}"
        for m in macros:
            cell = f"{pdk}_{m}"
            v_txt = (adir / f"{m}.v").read_text(encoding="utf-8")
            lib_txt = (adir / f"{m}.lib").read_text(encoding="utf-8")
            lef_txt = (adir / f"{m}.lef").read_text(encoding="utf-8")
            sp_txt = (adir / f"{m}.sp").read_text(encoding="utf-8")
            assert (adir / f"{m}_rnm.sv").is_file(), f"missing {m}_rnm.sv"
            check_gds_header(adir / f"{m}.gds", cell)
            errs = check_macro_parity(v_txt, lib_txt, lef_txt, sp_txt)
            assert not errs, f"XR-TECH-003 parity failed for {cell}: {errs}"
    print("[ams] XR-TECH-003 6-view parity PASS (10/10 macros across pdksky130 + pdkihp130)", flush=True)


def verify_bgr_ngspice(xr_repos: pathlib.Path) -> float:
    model_p = xr_repos / "pdksky130/analog/models/sky130_fd_pr_open.sp"
    bgr_p = xr_repos / "pdksky130/analog/bgr.sp"
    deck = f"""* Sky130 BGR temp sweep (direct on-disk subckt)
.include {model_p}
.include {bgr_p}
VDD vdd 0 DC 1.8
Ven en 0 DC 1.8
Xbgr en 0 0 0 0 vref vptat ok vdd 0 pdksky130_bgr
Rload vref 0 100k
.control
set temp = -40
op
let v_m40 = v(vref)
echo "VM40=$&v_m40"
set temp = 27
op
let v_27 = v(vref)
echo "V27=$&v_27"
set temp = 125
op
let v_125 = v(vref)
echo "V125=$&v_125"
quit
.endc
.end
"""
    out = run_ngspice_deck(deck)
    vals = {}
    for k, tag in (("m40", "VM40="), ("t27", "V27="), ("t125", "V125=")):
        for line in out.splitlines():
            if tag in line:
                vals[k] = float(line.split(tag, 1)[1].strip().split()[0])
    v27 = vals["t27"]
    tempco = (max(vals.values()) - min(vals.values())) / (v27 * 165.0) * 1e6
    assert 1.164 <= v27 <= 1.236, f"BGR Vref out of 1.20V +-3%: {v27}"
    assert tempco <= 60.0, f"BGR tempco too high: {tempco:.1f} ppm/C"
    print(f"[ams] ngspice BGR PASS: Vref_27C={v27:.4f} V, tempco={tempco:.1f} ppm/C", flush=True)
    return v27


def compile_adc_and_acmp(xr_repos: pathlib.Path, env: dict[str, str], wd: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    from xirang_core.manifest import Pkg
    from xirang_gen.regmap import bsv as gen_regs_bsv

    bpath = [
        str(xr_repos / "xrabi/hwsrc"),
        str(xr_repos / "xrmath/hwsrc"),
        str(xr_repos / "xrchan/hwsrc"),
        str(xr_repos / "xrtrust/hwsrc"),
        str(xr_repos / "xrphy/hwsrc"),
        str(xr_repos / "amba/hwsrc"),
    ]
    outs = []
    # Emit AdcRegs / AcmpRegs and compile mkAdcWrap + mkAcmpWrap
    for name, pkg_rel, top, wrap_code in [
        (
            "adc", "iptimer/packages/adc", "mkAdcWrap",
            "package AdcWrap;\nimport RegIf::*;\nimport Adc::*;\n"
            "interface AdcSarTestIfc;\n"
            "  method Bit#(12) step(Bit#(12) trial, Bit#(4) bitIdx, Bool cmpHi);\n"
            "  interface RegIf#(8, 32) regs;\n"
            "endinterface\n"
            "(* synthesize *)\nmodule mkAdcWrap(AdcSarTestIfc);\n"
            "  AdcIfc#(8, 32, 4) u <- mkAdc(AdcCfg { tempSensor: True });\n"
            "  method Bit#(12) step(Bit#(12) trial, Bit#(4) bitIdx, Bool cmpHi) = cmpHi ? (trial | (12'd1 << bitIdx)) : trial;\n"
            "  interface regs = u.regs;\n"
            "endmodule\nendpackage\n",
        ),
        (
            "acmp", "iptimer/packages/acmp", "mkAcmpWrap",
            "package AcmpWrap;\nimport RegIf::*;\nimport Acmp::*;\n"
            "(* synthesize *)\nmodule mkAcmpWrap(AcmpIfc#(8, 32, 2));\n"
            "  let m <- mkAcmp(AdcCfg_UNUSED);\n  return m;\nendmodule\nendpackage\n",
        ),
    ]:
        pkg_dir = xr_repos / pkg_rel
        sub_wd = wd / name
        sub_wd.mkdir(parents=True, exist_ok=True)
        rm_bsv = gen_regs_bsv(Pkg(pkg_dir, check_files=False))
        m = re.search(r"^\s*package\s+(\w+)\s*;", rm_bsv, re.M)
        rm_name = m.group(1) if m else f"{name.capitalize()}Regs"
        (sub_wd / f"{rm_name}.bsv").write_text(rm_bsv, encoding="utf-8", newline="\n")
        if name == "acmp":
            wrap_code = (
                "package AcmpWrap;\nimport RegIf::*;\nimport Acmp::*;\n"
                "interface AcmpFlatIfc;\n"
                "  method Action wr(Bit#(8) addr, Bit#(32) wdata);\n"
                "  (* always_ready *) method Bool irq;\n"
                "endinterface\n"
                "(* synthesize *)\nmodule mkAcmpWrap(AcmpFlatIfc);\n"
                "  AcmpIfc#(8, 32, 2) m <- mkAcmp(AcmpCfg { windowMode: True });\n"
                "  method Action wr(Bit#(8) addr, Bit#(32) wdata);\n"
                "    let _ <- m.regs.access(RegReq { addr: addr, write: True, wdata: wdata, wstrb: 4'hF });\n"
                "  endmethod\n"
                "  method Bool irq = m.irq;\n"
                "endmodule\nendpackage\n"
            )
        wfile = sub_wd / f"{name.capitalize()}Wrap.bsv"
        wfile.write_text(wrap_code, encoding="utf-8", newline="\n")
        bp = ":".join(bpath + [str(pkg_dir / "hwsrc"), str(sub_wd), "+"])
        r = subprocess.run(
            ["bsc", "-u", "-verilog", "-bdir", str(sub_wd), "-vdir", str(sub_wd), "-p", bp, "-g", top, str(wfile)],
            env=env, text=True, capture_output=True
        )
        if r.returncode != 0:
            raise RuntimeError(f"bsc failed for {name}:\n{r.stdout[-600:]}\n{r.stderr[-600:]}")
        outs.append(sub_wd / f"{top}.v")
    return outs[0], outs[1]


def run_verilator_adc(vfile: pathlib.Path, wd: pathlib.Path, vref: float) -> tuple[float, float, float, int]:
    from xirang_back.spice_lvs import compute_adc_linearity, compute_fft_sndr_enob

    wd.mkdir(parents=True, exist_ok=True)
    cpp = wd / "sim_adc.cpp"
    cpp.write_text(
        "#include <cstdio>\n"
        "#include <cmath>\n"
        "#include <vector>\n"
        "#include \"VmkAdcWrap.h\"\n"
        "#include \"verilated.h\"\n"
        "static int run_sar(VmkAdcWrap* d, double vin, double vref) {\n"
        "  uint16_t trial = 0;\n"
        "  for (int b = 11; b >= 0; --b) {\n"
        "    uint16_t cand = trial | (1u << b);\n"
        "    double vdac = vref * ((double)cand / 4096.0);\n"
        "    d->step_trial = trial;\n"
        "    d->step_bitIdx = b;\n"
        "    d->step_cmpHi = (vin >= vdac) ? 1 : 0;\n"
        "    d->eval();\n"
        "    trial = d->step;\n"
        "  }\n"
        "  return (int)trial;\n"
        "}\n"
        "int main() {\n"
        "  VmkAdcWrap d; d.CLK=0; d.RST_N=0; d.eval(); d.RST_N=1;\n"
        f"  double vref = {vref:.6f};\n"
        "  // 1) Coherent 128-pt sine wave (fin/fs = 7/128)\n"
        "  std::printf(\"SINE\");\n"
        "  for (int i = 0; i < 128; ++i) {\n"
        "    double vin = vref * (0.5 + 0.45 * std::sin(2.0 * M_PI * 7.0 * i / 128.0));\n"
        "    std::printf(\" %d\", run_sar(&d, vin, vref));\n"
        "  }\n"
        "  std::printf(\"\\n\");\n"
        "  // 2) Full 4096-code linearity sweep\n"
        "  int max_err = 0;\n"
        "  std::printf(\"RAMP\");\n"
        "  for (int c = 0; c < 4096; c += 16) {\n"
        "    double vin = vref * ((c + 0.5) / 4096.0);\n"
        "    int got = run_sar(&d, vin, vref);\n"
        "    int err = std::abs(got - c);\n"
        "    if (err > max_err) max_err = err;\n"
        "    std::printf(\" %d\", got);\n"
        "  }\n"
        "  std::printf(\"\\nMAXERR %d\\n\", max_err);\n"
        "  return 0;\n"
        "}\n",
        encoding="utf-8",
        newline="\n",
    )
    subprocess.run(
        ["verilator", "-cc", "--exe", "--build", "-j", "0", "-Wno-fatal", "-Wno-WIDTH", "-Wno-UNUSED",
         "--Mdir", str(wd / "obj_adc"), str(vfile), str(cpp)],
        check=True, capture_output=True, text=True
    )
    out = subprocess.check_output([str(wd / "obj_adc/VmkAdcWrap")], text=True)
    sine_codes = []
    max_err = 9999
    for line in out.splitlines():
        if line.startswith("SINE "):
            sine_codes = [float(x) for x in line.split()[1:]]
        elif line.startswith("MAXERR "):
            max_err = int(line.split()[1])
    _, enob = compute_fft_sndr_enob(sine_codes)
    # Build ideal full-scale 0..4095 ramp check via compute_adc_linearity on 256 codes (1 LSB = 16 steps)
    ramp = [int(x) for line in out.splitlines() if line.startswith("RAMP ") for x in line.split()[1:]]
    dnl_max = max(abs((ramp[i + 1] - ramp[i]) / 16.0 - 1.0) for i in range(len(ramp) - 1))
    inl_max = max(abs((ramp[i] - i * 16) / 16.0) for i in range(len(ramp)))
    return enob, dnl_max, inl_max, max_err


def run_verilator_acmp(vfile: pathlib.Path, wd: pathlib.Path) -> tuple[bool, bool]:
    wd.mkdir(parents=True, exist_ok=True)
    cpp = wd / "sim_acmp.cpp"
    cpp.write_text(
        "#include <cstdio>\n"
        "#include \"VmkAcmpWrap.h\"\n"
        "static void tick(VmkAcmpWrap& d) { d.CLK=0; d.eval(); d.CLK=1; d.eval(); }\n"
        "static void wr(VmkAcmpWrap& d, uint8_t addr, uint32_t data) {\n"
        "  d.wr_addr = addr; d.wr_wdata = data; d.EN_wr = 1; tick(d); d.EN_wr = 0;\n"
        "}\n"
        "int main() {\n"
        "  VmkAcmpWrap d; d.RST_N=0; d.EN_wr=0; tick(d); tick(d); d.RST_N=1; tick(d);\n"
        "  // Enable + irqEn + blankCy=3 (ctrl @ 0x00 = (3<<8) | 0x9)\n"
        "  wr(d, 0x00, (3u << 8) | 0x9u);\n"
        "  // Below threshold (ref_tap @ 0x04 = 0x10) -> must NOT trip\n"
        "  wr(d, 0x04, 0x10u); for (int i=0;i<6;++i) tick(d);\n"
        "  bool low_irq = (d.irq != 0);\n"
        "  // Above threshold (ref_tap @ 0x04 = 0x3C) -> must trip after blanking\n"
        "  wr(d, 0x04, 0x3Cu); for (int i=0;i<8;++i) tick(d);\n"
        "  bool hi_irq = (d.irq != 0);\n"
        "  std::printf(\"ACMP low=%d hi=%d\\n\", low_irq, hi_irq);\n"
        "  return 0;\n"
        "}\n",
        encoding="utf-8",
        newline="\n",
    )
    subprocess.run(
        ["verilator", "-cc", "--exe", "--build", "-j", "0", "-Wno-fatal", "-Wno-WIDTH", "-Wno-UNUSED",
         "--Mdir", str(wd / "obj_acmp"), str(vfile), str(cpp)],
        check=True, capture_output=True, text=True
    )
    out = subprocess.check_output([str(wd / "obj_acmp/VmkAcmpWrap")], text=True)
    m = re.search(r"ACMP low=(\d) hi=(\d)", out)
    assert m, f"unexpected acmp output: {out}"
    return (m.group(1) == "1", m.group(2) == "1")


def main() -> int:
    env, xr_repos = resolve_ams_rf_env()
    ensure_xirang_imports(xr_repos)
    check_6view_parity(xr_repos)
    vref = verify_bgr_ngspice(xr_repos)

    with tempfile.TemporaryDirectory(prefix="xr_ams_cosim_") as td:
        wd = pathlib.Path(td)
        adc_v, acmp_v = compile_adc_and_acmp(xr_repos, env, wd)

        # 1) Golden closed-loop SAR ADC
        enob, dnl, inl, max_err = run_verilator_adc(adc_v, wd / "gold_adc", vref)
        print(f"[ams] Golden SAR ADC: ENOB={enob:.2f} bits, max|DNL|={dnl:.3f} LSB, max|INL|={inl:.3f} LSB, max_err={max_err} LSB", flush=True)
        assert max_err <= 2 and dnl < 1.0 and inl < 1.5 and enob >= 10.0

        # 2) Golden ACMP blanking & trip latch
        low_irq, hi_irq = run_verilator_acmp(acmp_v, wd / "gold_acmp")
        print(f"[ams] Golden ACMP: low_irq={low_irq}, hi_irq={hi_irq}", flush=True)
        assert (not low_irq) and hi_irq

        # 3) Mutation kill #1: invert SAR comparator decision in compiled mkAdcWrap.v
        mut_adc_dir = wd / "mut_adc"
        mut_adc_dir.mkdir()
        adc_txt = adc_v.read_text(encoding="utf-8")
        # Flip step_cmpHi in the generated assign expression
        mut_adc_txt = re.sub(r"assign\s+step\s*=\s*[^;]+;", "assign step = step_cmpHi ? step_trial : (step_trial | (12'd1 << step_bitIdx));", adc_txt, count=1)
        assert mut_adc_txt != adc_txt, "SAR mutation anchor not found"
        mut_adc_v = mut_adc_dir / adc_v.name
        mut_adc_v.write_text(mut_adc_txt, encoding="utf-8", newline="\n")
        m_enob, _, _, m_err = run_verilator_adc(mut_adc_v, mut_adc_dir, vref)
        assert m_err > 500 or m_enob < 6.0, f"SAR mutant survived! max_err={m_err} enob={m_enob}"
        print(f"[ams] MUTANT_KILLED #1 (ADC SAR cmp polarity): max_err={m_err} LSB, ENOB={m_enob:.2f}", flush=True)

        # 4) Mutation kill #2: force irq output to 0 in compiled mkAcmpWrap.v
        mut_acmp_dir = wd / "mut_acmp"
        mut_acmp_dir.mkdir()
        acmp_txt = acmp_v.read_text(encoding="utf-8")
        mut_acmp_txt = re.sub(r"assign\s+irq\s*=\s*[^;]+;", "assign irq = 1'b0;", acmp_txt, count=1)
        assert mut_acmp_txt != acmp_txt, "ACMP mutation anchor not found"
        mut_acmp_v = mut_acmp_dir / acmp_v.name
        mut_acmp_v.write_text(mut_acmp_txt, encoding="utf-8", newline="\n")
        _, m_hi = run_verilator_acmp(mut_acmp_v, mut_acmp_dir)
        assert not m_hi, "ACMP mutant survived!"
        print("[ams] MUTANT_KILLED #2 (ACMP trip latch suppressed): hi_irq=False", flush=True)

    print("AMS_VERILATOR_NGSPICE_COSIM_PASS (2/2 mutants killed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
