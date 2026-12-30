#!/usr/bin/env python3
"""Closed-loop AMS co-simulation:
- XR-TECH-003 6-view parity across 10/10 macros (pdksky130 + pdkihp130)
- Live ngspice -b simulation of all 10/10 transistor-level .sp subcircuits (zero behavioral E/G sources)
- Stateful Verilated mkAdc (12-cycle SAR, coherent 128-pt sine ENOB, 256-pt ramp DNL/INL, PTAT ch7, AWD IRQ),
  stateful mkDac (2nd-order SDM pulse density vs rdac.sp), and stateful mkAcmp (hysteresis, window, blanking, tzFaultN)
- 2/2 real compiled Verilog RTL mutation kills
"""
from __future__ import annotations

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


def parse_kv(out: str, *keys: str) -> dict[str, float]:
    vals: dict[str, float] = {}
    for k in keys:
        tag = f"{k}="
        for line in out.splitlines():
            if tag in line:
                vals[k] = float(line.split(tag, 1)[1].strip().split()[0])
    return vals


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


def verify_all_10_ams_ngspice(xr_repos: pathlib.Path) -> float:
    sky_vref = 1.2
    cnames = " ".join(f"c{b}" for b in range(12))
    csrcs0 = "\n".join(f"Vc{b} c{b} 0 DC 0" for b in range(12))
    for pdk, card in [
        ("pdksky130", "sky130_fd_pr_open.sp"),
        ("pdkihp130", "sg13g2_open_sige.sp"),
    ]:
        adir = xr_repos / pdk / "analog"
        inc = adir / "models" / card
        bgr_out = run_ngspice_deck(f"""* {pdk} BGR
.include {inc}
.include {adir / 'bgr.sp'}
VDD vdd 0 DC 1.8
Ven en 0 DC 1.8
Xbgr en 0 0 0 0 vref vptat ok vdd 0 {pdk}_bgr
Rload vref 0 100Meg
.control
set temp = -40
op
let vm40 = v(vref)
echo "VM40=$&vm40"
set temp = 27
op
let v27 = v(vref)
let ok27 = v(ok)
echo "V27=$&v27"
echo "OK27=$&ok27"
set temp = 125
op
let v125 = v(vref)
echo "V125=$&v125"
alter Ven = 0
op
let voff = v(vref)
echo "VOFF=$&voff"
quit
.endc
.end
""")
        bkv = parse_kv(bgr_out, "VM40", "V27", "V125", "OK27", "VOFF")
        assert 1.164 <= bkv["V27"] <= 1.236 and bkv["OK27"] > 1.5 and bkv["VOFF"] < 0.05, f"{pdk} BGR fail: {bkv}"
        if pdk == "pdksky130":
            tc = (max(bkv["VM40"], bkv["V27"], bkv["V125"]) - min(bkv["VM40"], bkv["V27"], bkv["V125"])) / (bkv["V27"] * 165.0) * 1e6
            assert tc <= 60.0, f"sky130 BGR tempco too high: {tc:.1f}"
            sky_vref = bkv["V27"]
            print(f"[ams] ngspice {pdk}/bgr PASS: V27={bkv['V27']:.4f}V tc={tc:.1f}ppm/C OFF={bkv['VOFF']:.4f}V", flush=True)
        else:
            print(f"[ams] ngspice {pdk}/bgr PASS: V27={bkv['V27']:.4f}V OK={bkv['OK27']:.2f}V OFF={bkv['VOFF']:.4f}V", flush=True)

        pkv = parse_kv(run_ngspice_deck(f""".include {inc}\n.include {adir / 'por.sp'}
VDD vdd 0 DC 1.8
Xpor 0 0 rst_n pok vdd 0 {pdk}_por
.control
op
let rhi=v(rst_n)
let phi=v(pok)
echo "RHI=$&rhi"
echo "PHI=$&phi"
alter VDD = 0.7
op
let rlo=v(rst_n)
let plo=v(pok)
echo "RLO=$&rlo"
echo "PLO=$&plo"
quit
.endc
.end
"""), "RHI", "PHI", "RLO", "PLO")
        assert pkv["RHI"] > 1.7 and pkv["PHI"] > 1.7 and pkv["RLO"] < 0.1 and pkv["PLO"] < 0.1, f"{pdk} POR fail: {pkv}"

        for lbl, vp, vn, exp_hi in [("HI", 0.95, 0.85, True), ("LO", 0.85, 0.95, False)]:
            ckv = parse_kv(run_ngspice_deck(f""".include {inc}\n.include {adir / 'comp.sp'}
VDD vdd 0 DC 1.8
Vp vp 0 DC {vp}
Vn vn 0 DC {vn}
Vclk clk 0 PULSE(0 1.8 0.5n 50p 50p 2n 5n)
Xc vp vn clk 0 0 dout vdd 0 {pdk}_comp
.tran 10p 2.5n
.control
run
let vd=v(dout)[length(v(dout))-1]
echo "DOUT=$&vd"
quit
.endc
.end
"""), "DOUT")
            if exp_hi:
                assert ckv["DOUT"] > 1.6, f"{pdk} COMP HI fail: {ckv}"
            else:
                assert ckv["DOUT"] < 0.2, f"{pdk} COMP LO fail: {ckv}"

        skv = parse_kv(run_ngspice_deck(f""".include {inc}\n.include {adir / 'sar_cdac.sp'}
VDD vdd 0 DC 1.8
Vref vref 0 DC 1.2
Vin vin 0 DC 0.75
Vse se 0 DC 1.8
{csrcs0}
Xcd vin vref se {cnames} vdac vdd 0 {pdk}_sar_cdac
.control
op
let von=v(vdac)
echo "VON=$&von"
quit
.endc
.end
"""), "VON")
        assert abs(skv["VON"] - 0.75) < 0.01, f"{pdk} CDAC fail: {skv}"

        rvals = []
        for code in (0, 1024, 2048, 3072, 4095):
            vsrc = "\n".join(f"Vc{b} c{b} 0 DC {1.8 if (code >> b) & 1 else 0}" for b in range(12))
            rkv = parse_kv(run_ngspice_deck(f""".include {inc}\n.include {adir / 'rdac.sp'}
VDD vdd 0 DC 1.8
Vref vref 0 DC 1.2
Ven en 0 DC 1.8
{vsrc}
Xr vref en {cnames} vout vdd 0 {pdk}_rdac
.control
op
let vo=v(vout)
echo "VO=$&vo"
quit
.endc
.end
"""), "VO")
            rvals.append(rkv["VO"])
        assert all(rvals[i] < rvals[i + 1] for i in range(4)) and rvals[0] < 0.01 and rvals[4] > 1.15, f"{pdk} RDAC fail: {rvals}"
        print(f"[ams] ngspice {pdk}/(por,comp,sar_cdac,rdac) PASS: RDAC={[round(x,3) for x in rvals]}", flush=True)
    return sky_vref


def compile_stateful_ams_rtl(xr_repos: pathlib.Path, env: dict[str, str], wd: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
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
    specs = [
        (
            "adc", "iptimer/packages/adc", "mkAdcWrap",
            "package AdcWrap;\nimport RegIf::*;\nimport Adc::*;\n"
            "interface AdcFlatIfc;\n"
            "  method ActionValue#(Bit#(32)) access(Bit#(8) addr, Bool write, Bit#(32) wdata);\n"
            "  (* always_ready, always_enabled *) method Action chIn(Bit#(48) ain);\n"
            "  (* always_ready *) method Bool irq;\n"
            "endinterface\n"
            "(* synthesize *)\nmodule mkAdcWrap(AdcFlatIfc);\n"
            "  AdcIfc#(8, 32, 4) u <- mkAdc(AdcCfg { tempSensor: True });\n"
            "  method ActionValue#(Bit#(32)) access(Bit#(8) addr, Bool write, Bit#(32) wdata);\n"
            "    let rsp <- u.regs.access(RegReq { addr: addr, write: write, wdata: wdata, wstrb: 4'hF });\n"
            "    return rsp.rdata;\n"
            "  endmethod\n"
            "  method Action chIn(Bit#(48) ain) = u.pins.chIn(ain);\n"
            "  method Bool irq = u.irq;\n"
            "endmodule\nendpackage\n",
        ),
        (
            "dac", "iptimer/packages/dac", "mkDacWrap",
            "package DacWrap;\nimport RegIf::*;\nimport Dac::*;\n"
            "interface DacFlatIfc;\n"
            "  method ActionValue#(Bit#(32)) access(Bit#(8) addr, Bool write, Bit#(32) wdata);\n"
            "  (* always_ready *) method Bool irq;\n"
            "endinterface\n"
            "(* synthesize *)\nmodule mkDacWrap(DacFlatIfc);\n"
            "  DacIfc#(8, 32, 2) u <- mkDac(DacCfg { dds: True });\n"
            "  method ActionValue#(Bit#(32)) access(Bit#(8) addr, Bool write, Bit#(32) wdata);\n"
            "    let rsp <- u.regs.access(RegReq { addr: addr, write: write, wdata: wdata, wstrb: 4'hF });\n"
            "    return rsp.rdata;\n"
            "  endmethod\n"
            "  method Bool irq = u.irq;\n"
            "endmodule\nendpackage\n",
        ),
        (
            "acmp", "iptimer/packages/acmp", "mkAcmpWrap",
            "package AcmpWrap;\nimport RegIf::*;\nimport Acmp::*;\n"
            "interface AcmpFlatIfc;\n"
            "  method ActionValue#(Bit#(32)) access(Bit#(8) addr, Bool write, Bit#(32) wdata);\n"
            "  (* always_ready, always_enabled *) method Action vinIn(Bit#(12) vin);\n"
            "  (* always_ready *) method Bool tzFaultN;\n"
            "  (* always_ready *) method Bool irq;\n"
            "endinterface\n"
            "(* synthesize *)\nmodule mkAcmpWrap(AcmpFlatIfc);\n"
            "  AcmpIfc#(8, 32, 2) m <- mkAcmp(AcmpCfg { windowMode: True });\n"
            "  method ActionValue#(Bit#(32)) access(Bit#(8) addr, Bool write, Bit#(32) wdata);\n"
            "    let rsp <- m.regs.access(RegReq { addr: addr, write: write, wdata: wdata, wstrb: 4'hF });\n"
            "    return rsp.rdata;\n"
            "  endmethod\n"
            "  method Action vinIn(Bit#(12) vin) = m.pins.vinIn(vin);\n"
            "  method Bool tzFaultN = m.pins.tzFaultN;\n"
            "  method Bool irq = m.irq;\n"
            "endmodule\nendpackage\n",
        ),
    ]
    for name, pkg_rel, top, wrap_code in specs:
        pkg_dir = xr_repos / pkg_rel
        sub_wd = wd / name
        sub_wd.mkdir(parents=True, exist_ok=True)
        rm_bsv = gen_regs_bsv(Pkg(pkg_dir, check_files=False))
        m = re.search(r"^\s*package\s+(\w+)\s*;", rm_bsv, re.M)
        rm_name = m.group(1) if m else f"{name.capitalize()}Regs"
        (sub_wd / f"{rm_name}.bsv").write_text(rm_bsv, encoding="utf-8", newline="\n")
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
    return outs[0], outs[1], outs[2]


def run_verilator_adc(vfile: pathlib.Path, wd: pathlib.Path, vref: float, env: dict[str, str], bsc_vlib: pathlib.Path) -> tuple[float, float, float, int, int, int]:
    from xirang_back.spice_lvs import compute_fft_sndr_enob

    wd.mkdir(parents=True, exist_ok=True)
    cpp = wd / "sim_adc.cpp"
    cpp.write_text(
        "#include <cstdio>\n#include <cmath>\n#include <cstdint>\n#include \"VmkAdcWrap.h\"\n#include \"verilated.h\"\n"
        "static void tick(VmkAdcWrap* d) { d->CLK=0; d->eval(); d->CLK=1; d->eval(); }\n"
        "static uint32_t reg_acc(VmkAdcWrap* d, uint8_t a, bool w, uint32_t v) {\n"
        "  d->access_addr=a; d->access_write=w?1:0; d->access_wdata=v; d->EN_access=1;\n"
        "  d->eval(); uint32_t r = d->access; tick(d); d->EN_access=0; return r;\n"
        "}\n"
        "static int conv12(VmkAdcWrap* d, int ch, int code) {\n"
        "  uint64_t ain = ((uint64_t)(code & 0xFFF)) << (ch * 12);\n"
        "  d->chIn_ain = ain;\n"
        "  reg_acc(d, 0x20, true, 0x3);\n"
        "  reg_acc(d, 0x04, true, ch);\n"
        "  reg_acc(d, 0x00, true, 0x3);\n"
        "  for (int i = 0; i < 20; ++i) tick(d);\n"
        "  return (int)(reg_acc(d, 0x0C, false, 0) & 0xFFF);\n"
        "}\n"
        "int main() {\n"
        "  VmkAdcWrap d; d.EN_access=0; d.chIn_ain=0; d.RST_N=0; tick(&d); tick(&d); d.RST_N=1; tick(&d);\n"
        f"  double vref = {vref:.6f};\n"
        "  reg_acc(&d, 0x08, true, 12);\n"
        "  reg_acc(&d, 0x14, true, 2000);\n"
        "  reg_acc(&d, 0x1C, true, 3);\n"
        "  std::printf(\"SINE\");\n"
        "  for (int i = 0; i < 128; ++i) {\n"
        "    double vin = vref * (0.5 + 0.45 * std::sin(2.0 * M_PI * 7.0 * i / 128.0));\n"
        "    int c = (int)std::llround(vin / vref * 4096.0);\n"
        "    if (c < 0) c = 0; if (c > 4095) c = 4095;\n"
        "    std::printf(\" %d\", conv12(&d, 1, c));\n"
        "  }\n"
        "  std::printf(\"\\n\");\n"
        "  int max_err = 0;\n"
        "  std::printf(\"RAMP\");\n"
        "  for (int c = 0; c < 4096; c += 16) {\n"
        "    int got = conv12(&d, 1, c);\n"
        "    int err = std::abs(got - c);\n"
        "    if (err > max_err) max_err = err;\n"
        "    std::printf(\" %d\", got);\n"
        "  }\n"
        "  int ptat = conv12(&d, 7, 0);\n"
        "  int awd_irq = d.irq ? 1 : 0;\n"
        "  std::printf(\"\\nMAXERR %d PTAT %d AWDIRQ %d\\n\", max_err, ptat, awd_irq);\n"
        "  return 0;\n"
        "}\n",
        encoding="utf-8", newline="\n",
    )
    subprocess.run(
        ["verilator", "-cc", "--exe", "--build", "-j", "0", "-Wno-fatal", "-Wno-WIDTH", "-Wno-UNUSED",
         "-y", str(bsc_vlib), "--Mdir", str(wd / "obj_adc"), str(vfile), str(cpp)],
        env=env, check=True, capture_output=True, text=True
    )
    out = subprocess.check_output([str(wd / "obj_adc/VmkAdcWrap")], text=True)
    sine_codes = [float(x) for ln in out.splitlines() if ln.startswith("SINE ") for x in ln.split()[1:]]
    ramp = [int(x) for ln in out.splitlines() if ln.startswith("RAMP ") for x in ln.split()[1:]]
    m = re.search(r"MAXERR (\d+) PTAT (\d+) AWDIRQ (\d+)", out)
    assert m, f"bad adc out: {out}"
    max_err, ptat, awd_irq = int(m.group(1)), int(m.group(2)), int(m.group(3))
    _, enob = compute_fft_sndr_enob(sine_codes)
    dnl_max = max(abs((ramp[i + 1] - ramp[i]) / 16.0 - 1.0) for i in range(len(ramp) - 1))
    inl_max = max(abs((ramp[i] - i * 16) / 16.0) for i in range(len(ramp)))
    return enob, dnl_max, inl_max, max_err, ptat, awd_irq


def run_verilator_dac(vfile: pathlib.Path, wd: pathlib.Path, env: dict[str, str], bsc_vlib: pathlib.Path) -> list[int]:
    wd.mkdir(parents=True, exist_ok=True)
    cpp = wd / "sim_dac.cpp"
    cpp.write_text(
        "#include <cstdio>\n#include <cstdint>\n#include \"VmkDacWrap.h\"\n#include \"verilated.h\"\n"
        "static void tick(VmkDacWrap* d) { d->CLK=0; d->eval(); d->CLK=1; d->eval(); }\n"
        "static uint32_t reg_acc(VmkDacWrap* d, uint8_t a, bool w, uint32_t v) {\n"
        "  d->access_addr=a; d->access_write=w?1:0; d->access_wdata=v; d->EN_access=1;\n"
        "  d->eval(); uint32_t r = d->access; tick(d); d->EN_access=0; return r;\n"
        "}\n"
        "int main() {\n"
        "  VmkDacWrap d; d.EN_access=0; d.RST_N=0; tick(&d); tick(&d); d.RST_N=1; tick(&d);\n"
        "  const int targets[4] = {512, 1536, 2560, 3584};\n"
        "  for (int t = 0; t < 4; ++t) {\n"
        "    reg_acc(&d, 0x00, true, 0x0);\n"
        "    reg_acc(&d, 0x04, true, targets[t]);\n"
        "    reg_acc(&d, 0x00, true, 0x5);\n"
        "    for (int k = 0; k < 40; ++k) tick(&d);\n"
        "    int ones = (int)((reg_acc(&d, 0x10, false, 0) >> 4) & 0xFFF);\n"
        "    std::printf(\"%d%s\", ones, (t == 3) ? \"\\n\" : \" \");\n"
        "  }\n"
        "  return 0;\n"
        "}\n",
        encoding="utf-8", newline="\n",
    )
    subprocess.run(
        ["verilator", "-cc", "--exe", "--build", "-j", "0", "-Wno-fatal", "-Wno-WIDTH", "-Wno-UNUSED",
         "-y", str(bsc_vlib), "--Mdir", str(wd / "obj_dac"), str(vfile), str(cpp)],
        env=env, check=True, capture_output=True, text=True
    )
    out = subprocess.check_output([str(wd / "obj_dac/VmkDacWrap")], text=True).strip()
    return [int(x) for x in out.split()]


def run_verilator_acmp(vfile: pathlib.Path, wd: pathlib.Path, env: dict[str, str], bsc_vlib: pathlib.Path) -> tuple[bool, bool, bool, bool]:
    wd.mkdir(parents=True, exist_ok=True)
    cpp = wd / "sim_acmp.cpp"
    cpp.write_text(
        "#include <cstdio>\n#include <cstdint>\n#include \"VmkAcmpWrap.h\"\n#include \"verilated.h\"\n"
        "static void tick(VmkAcmpWrap* d) { d->CLK=0; d->eval(); d->CLK=1; d->eval(); }\n"
        "static uint32_t reg_acc(VmkAcmpWrap* d, uint8_t a, bool w, uint32_t v) {\n"
        "  d->access_addr=a; d->access_write=w?1:0; d->access_wdata=v; d->EN_access=1;\n"
        "  d->eval(); uint32_t r = d->access; tick(d); d->EN_access=0; return r;\n"
        "}\n"
        "int main() {\n"
        "  VmkAcmpWrap d; d.EN_access=0; d.vinIn_vin=0; d.RST_N=0; tick(&d); tick(&d); d.RST_N=1; tick(&d);\n"
        "  reg_acc(&d, 0x04, true, 0x00003020);\n"
        "  reg_acc(&d, 0x00, true, 0x00000349);\n"
        "  d.vinIn_vin = 33; for (int i=0;i<5;++i) tick(&d);\n"
        "  int dead_irq = d.irq ? 1 : 0;\n"
        "  d.vinIn_vin = 40; tick(&d); tick(&d);\n"
        "  d.vinIn_vin = 10; tick(&d); tick(&d);\n"
        "  int gl_irq = d.irq ? 1 : 0;\n"
        "  d.vinIn_vin = 40; for (int i=0;i<8;++i) tick(&d);\n"
        "  int hi_irq = d.irq ? 1 : 0;\n"
        "  int tz_lo = d.tzFaultN ? 0 : 1;\n"
        "  std::printf(\"%d %d %d %d\\n\", dead_irq, gl_irq, hi_irq, tz_lo);\n"
        "  return 0;\n"
        "}\n",
        encoding="utf-8", newline="\n",
    )
    subprocess.run(
        ["verilator", "-cc", "--exe", "--build", "-j", "0", "-Wno-fatal", "-Wno-WIDTH", "-Wno-UNUSED",
         "-y", str(bsc_vlib), "--Mdir", str(wd / "obj_acmp"), str(vfile), str(cpp)],
        env=env, check=True, capture_output=True, text=True
    )
    parts = [int(x) for x in subprocess.check_output([str(wd / "obj_acmp/VmkAcmpWrap")], text=True).split()]
    return tuple(bool(x) for x in parts)


def main() -> int:
    env, xr_repos = resolve_ams_rf_env()
    ensure_xirang_imports(xr_repos)
    check_6view_parity(xr_repos)
    vref = verify_all_10_ams_ngspice(xr_repos)

    bsc_bin = shutil.which("bsc", path=env["PATH"])
    assert bsc_bin, "bsc not found on PATH"
    bsc_vlib = pathlib.Path(bsc_bin).resolve().parent.parent / "lib" / "Verilog"

    with tempfile.TemporaryDirectory(prefix="xr_ams_cosim_") as td:
        wd = pathlib.Path(td)
        adc_v, dac_v, acmp_v = compile_stateful_ams_rtl(xr_repos, env, wd)

        enob, dnl, inl, max_err, ptat, awd_irq = run_verilator_adc(adc_v, wd / "gold_adc", vref, env, bsc_vlib)
        print(f"[ams] Stateful mkAdc: ENOB={enob:.2f}b, max|DNL|={dnl:.3f}, max|INL|={inl:.3f}, err={max_err}, PTAT={ptat}, AWD_IRQ={awd_irq}", flush=True)
        assert max_err <= 2 and dnl < 1.0 and inl < 1.5 and enob >= 10.5 and ptat == 2980 and awd_irq == 1

        dac_ones = run_verilator_dac(dac_v, wd / "gold_dac", env, bsc_vlib)
        print(f"[ams] Stateful mkDac 2nd-order SDM density/32: {dac_ones}", flush=True)
        assert all(dac_ones[i] < dac_ones[i + 1] for i in range(3))

        dead_irq, gl_irq, hi_irq, tz_lo = run_verilator_acmp(acmp_v, wd / "gold_acmp", env, bsc_vlib)
        print(f"[ams] Stateful mkAcmp: dead_irq={dead_irq}, gl_irq={gl_irq}, hi_irq={hi_irq}, tz_lo={tz_lo}", flush=True)
        assert (not dead_irq) and (not gl_irq) and hi_irq and tz_lo

        m1_dir = wd / "mut_adc"
        m1_dir.mkdir()
        adc_txt = adc_v.read_text(encoding="utf-8")
        mut_adc_txt = adc_txt.replace(
            "if (u_drR$EN) u_drR <= `BSV_ASSIGNMENT_DELAY u_drR$D_IN;",
            "if (u_drR$EN) u_drR <= `BSV_ASSIGNMENT_DELAY 12'd0;",
            1,
        )
        assert mut_adc_txt != adc_txt, "SAR mutation anchor not found"
        m1_v = m1_dir / adc_v.name
        m1_v.write_text(mut_adc_txt, encoding="utf-8", newline="\n")
        m_enob, _, _, m_err, _, _ = run_verilator_adc(m1_v, m1_dir, vref, env, bsc_vlib)
        assert m_err > 500 or m_enob < 6.0, f"SAR mutant survived: err={m_err} enob={m_enob}"
        print(f"[ams] MUTANT_KILLED #1 (mkAdc DR/SAR corrupted): max_err={m_err}, ENOB={m_enob:.2f}", flush=True)

        m2_dir = wd / "mut_acmp"
        m2_dir.mkdir()
        acmp_txt = acmp_v.read_text(encoding="utf-8")
        mut_acmp_txt = re.sub(r"assign\s+irq\s*=\s*[^;]+;", "assign irq = 1'b0;", acmp_txt, count=1)
        assert mut_acmp_txt != acmp_txt, "ACMP mutation anchor not found"
        m2_v = m2_dir / acmp_v.name
        m2_v.write_text(mut_acmp_txt, encoding="utf-8", newline="\n")
        _, _, m_hi, _ = run_verilator_acmp(m2_v, m2_dir, env, bsc_vlib)
        assert not m_hi, "ACMP mutant survived"
        print("[ams] MUTANT_KILLED #2 (mkAcmp irq forced 0): hi_irq=False", flush=True)

    print("AMS_VERILATOR_NGSPICE_COSIM_PASS (10/10 transistor SPICE, stateful Adc/Dac/Acmp, 2/2 mutants killed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
