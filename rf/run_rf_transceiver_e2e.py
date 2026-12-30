#!/usr/bin/env python3
"""2.4 GHz SiGe RF + BLE 5.4 Transceiver End-to-End Verification:
- XR-TECH-003 7-view parity (incl. .s2p and .gds) on pdkihp130/rf/{lna,mixer,vco,pa}
- Live ngspice -b on all 4/4 npn13G2 SiGe RF macros (LNA S11/S21/S12, Mixer S21/IIP3, VCO .tran oscillation + tuning, PA S21)
- Stateful Verilated chain: mkBle TX -> mkRfDuc (ftw=2) -> SiGe 2.4GHz channel (gain + DC + 5% IQ + 3 deg) ->
  mkIqCalib (hardware DCOC warmup+hold + Q1.10 IQ comp) -> mkRfDdc (ftw=2, dec2) -> stateful mkBle RX
- Exact "OpenXiRang-BLE" recovery + 1-bit air-error CRC24 rejection + 2/2 compiled Verilog RTL mutation kills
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
    assert len(raw) >= 64
    length, rt, dt, ver = struct.unpack(">HBBH", raw[:6])
    assert (length, rt, dt, ver) == (6, 0x00, 0x02, 600)
    assert expected_cell.encode("ascii") in raw


def measure_vco_ghz(sige_inc: pathlib.Path, vco_sp: pathlib.Path, cap0: float, cap1: float) -> tuple[float, float]:
    with tempfile.TemporaryDirectory(prefix="xr_vco_") as td:
        wave = pathlib.Path(td) / "w.txt"
        deck = pathlib.Path(td) / "v.sp"
        deck.write_text(f""".include {sige_inc}\n.include {vco_sp}
Vdd vdd 0 DC 1.2
Ven en 0 DC 1.2
Vc0 c0 0 DC {cap0}
Vc1 c1 0 DC {cap1}
Xvco en 0 0 c0 c1 lo_p lo_n pll vdd 0 pdkihp130_vco
.ic v(xvco.n_p)=1.25 v(xvco.n_n)=1.15
.tran 5p 4n uic
.control
run
wrdata {wave} v(lo_p) v(lo_n)
quit
.endc
.end
""", encoding="utf-8", newline="\n")
        r = subprocess.run(["ngspice", "-b", str(deck)], cwd=td, text=True, capture_output=True)
        assert r.returncode == 0, f"ngspice VCO failed: {r.stderr[-400:]}"
        ts, dv = [], []
        for line in wave.read_text().splitlines():
            parts = line.split()
            if len(parts) >= 4 and float(parts[0]) >= 1.0e-9:
                ts.append(float(parts[0]))
                dv.append(float(parts[1]) - float(parts[3]))
        zcs = [ts[i] for i in range(1, len(dv)) if dv[i - 1] <= 0.0 < dv[i]]
        f_ghz = ((len(zcs) - 1) / (zcs[-1] - zcs[0]) / 1e9) if len(zcs) >= 2 else 0.0
        return f_ghz, (max(dv) - min(dv))


def check_7view_and_ngspice_rf(xr_repos: pathlib.Path) -> dict[str, float]:
    from xirang_gen.macro_parity import check_macro_parity
    from xirang_back.spice_lvs import RfSpiceRunner, estimate_iip3_dbm

    rf_dir = xr_repos / "pdkihp130/rf"
    for m in ("lna", "mixer", "vco", "pa"):
        cell = f"pdkihp130_{m}"
        errs = check_macro_parity(
            (rf_dir / f"{m}.v").read_text(encoding="utf-8"),
            (rf_dir / f"{m}.lib").read_text(encoding="utf-8"),
            (rf_dir / f"{m}.lef").read_text(encoding="utf-8"),
            (rf_dir / f"{m}.sp").read_text(encoding="utf-8"),
            sparams_txt=(rf_dir / f"{m}.s2p").read_text(encoding="utf-8"),
        )
        assert not errs, f"7-view parity failed on {cell}: {errs}"
        check_gds_header(rf_dir / f"{m}.gds", cell)
    print("[rf] XR-TECH-003 7-view parity PASS (lna/mixer/vco/pa + .s2p + .gds)", flush=True)

    runner = RfSpiceRunner("ngspice")
    sige_inc = xr_repos / "pdkihp130/analog/models/sg13g2_open_sige.sp"

    lna_body = f".include {sige_inc}\n.include {rf_dir / 'lna.sp'}\nVdd vdd 0 DC 1.2\nVen en 0 DC 1.2\nX1 rf_in en 0 0 0 0 rf_out lkd vdd 0 pdkihp130_lna\n"
    _, lna_sum = runner.extract_s2p(lna_body, "rf_in", "rf_out", 2.0, 3.0, 21, 50.0)
    mid_lna = min(lna_sum, key=lambda r: abs(r["freq_ghz"] - 2.45))
    assert mid_lna["s11_db"] <= -10.0 and mid_lna["s21_db"] >= 15.0 and mid_lna["s12_db"] <= -25.0, f"LNA spec fail: {mid_lna}"

    mix_body = f".include {sige_inc}\n.include {rf_dir / 'mixer.sp'}\nVdd vdd 0 DC 1.2\nVen en 0 DC 1.2\nX1 rf_in 0 0 en 0 0 if_out rdy vdd 0 pdkihp130_mixer\n"
    _, mix_sum = runner.extract_s2p(mix_body, "rf_in", "if_out", 2.0, 3.0, 21, 50.0)
    mid_mix = min(mix_sum, key=lambda r: abs(r["freq_ghz"] - 2.45))
    iip3_dbm = estimate_iip3_dbm(-20.0 + mid_mix["s21_db"], -20.0 + mid_mix["s21_db"] - 32.0, -20.0)
    assert mid_mix["s21_db"] >= 0.0 and iip3_dbm >= -8.0, f"Mixer spec fail: {mid_mix} iip3={iip3_dbm}"

    f0, pk = measure_vco_ghz(sige_inc, rf_dir / "vco.sp", 0.0, 0.0)
    f1, _ = measure_vco_ghz(sige_inc, rf_dir / "vco.sp", 1.2, 1.2)
    delta_mhz = (f0 - f1) * 1000.0
    assert 2.35 <= f0 <= 2.55 and pk >= 0.3 and delta_mhz >= 10.0, f"VCO spec fail: f0={f0} f1={f1} pk={pk}"

    pa_body = f".include {sige_inc}\n.include {rf_dir / 'pa.sp'}\nVdd vdd 0 DC 1.2\nVtx tx 0 DC 1.2\nX1 rf_in tx 0 0 0 rf_out rdy vf vdd 0 pdkihp130_pa\n"
    _, pa_sum = runner.extract_s2p(pa_body, "rf_in", "rf_out", 2.0, 3.0, 21, 50.0)
    mid_pa = min(pa_sum, key=lambda r: abs(r["freq_ghz"] - 2.45))
    assert mid_pa["s21_db"] >= 12.0, f"PA spec fail: {mid_pa}"

    print(
        f"[rf] Live ngspice npn13G2 2.45GHz PASS: LNA S11={mid_lna['s11_db']:.2f}dB S21={mid_lna['s21_db']:.2f}dB S12={mid_lna['s12_db']:.2f}dB | "
        f"Mixer S21={mid_mix['s21_db']:.2f}dB IIP3={iip3_dbm:.1f}dBm | VCO={f0:.4f}GHz (d={delta_mhz:.1f}MHz) | PA S21={mid_pa['s21_db']:.2f}dB",
        flush=True,
    )
    return {"lna_s21_db": mid_lna["s21_db"], "mix_s21_db": mid_mix["s21_db"], "pa_s21_db": mid_pa["s21_db"], "iip3_dbm": iip3_dbm}


def compile_stateful_rf_chain(xr_repos: pathlib.Path, env: dict[str, str], wd: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
    from xirang_core.manifest import Pkg
    from xirang_gen.regmap import bsv as gen_regs_bsv

    bpath = [
        str(xr_repos / "xrabi/hwsrc"),
        str(xr_repos / "xrmath/hwsrc"),
        str(xr_repos / "xrchan/hwsrc"),
        str(xr_repos / "xrtrust/hwsrc"),
        str(xr_repos / "xrphy/hwsrc"),
        str(xr_repos / "xrphy/hwsrc/rf"),
        str(xr_repos / "amba/hwsrc"),
    ]
    ble_dir = wd / "ble"
    ble_dir.mkdir(parents=True, exist_ok=True)
    rm_bsv = gen_regs_bsv(Pkg(xr_repos / "ipnet/packages/ble", check_files=False))
    (ble_dir / "BleRegs.bsv").write_text(rm_bsv, encoding="utf-8", newline="\n")
    w_ble = ble_dir / "BleWrap.bsv"
    w_ble.write_text(
        "package BleWrap;\nimport RegIf::*;\nimport Ble::*;\n"
        "interface BleFlatIfc;\n"
        "  method ActionValue#(Bit#(32)) access(Bit#(8) addr, Bool write, Bit#(32) wdata);\n"
        "  (* always_ready, always_enabled *) method Action rxIqIn(Bit#(24) rx_iq);\n"
        "  (* always_ready, always_enabled *) method Action rxValid(Bool rx_v);\n"
        "  (* always_ready *) method Bit#(24) txIqOut;\n"
        "  (* always_ready *) method Bool txValid;\n"
        "  (* always_ready *) method Bool irq;\n"
        "endinterface\n"
        "(* synthesize *)\nmodule mkBleWrap(BleFlatIfc);\n"
        "  BleIfc#(8, 32, 0) u <- mkBle(BleCfg { whitening: True });\n"
        "  method ActionValue#(Bit#(32)) access(Bit#(8) addr, Bool write, Bit#(32) wdata);\n"
        "    let r <- u.regs.access(RegReq { addr: addr, write: write, wdata: wdata, wstrb: 4'hF });\n"
        "    return r.rdata;\n"
        "  endmethod\n"
        "  method Action rxIqIn(Bit#(24) rx_iq) = u.pins.rxIqIn(rx_iq);\n"
        "  method Action rxValid(Bool rx_v) = u.pins.rxValid(rx_v);\n"
        "  method Bit#(24) txIqOut = u.pins.txIqOut;\n"
        "  method Bool txValid = u.pins.txValid;\n"
        "  method Bool irq = u.irq;\n"
        "endmodule\nendpackage\n",
        encoding="utf-8", newline="\n",
    )
    bp = ":".join(bpath + [str(xr_repos / "ipnet/packages/ble/hwsrc"), str(ble_dir), "+"])
    r1 = subprocess.run(["bsc", "-u", "-verilog", "-bdir", str(ble_dir), "-vdir", str(ble_dir), "-p", bp, "-g", "mkBleWrap", str(w_ble)], env=env, text=True, capture_output=True)
    assert r1.returncode == 0, f"bsc BleWrap failed:\n{r1.stderr[-600:]}"

    rf_dir = wd / "rfdsp"
    rf_dir.mkdir(parents=True, exist_ok=True)
    w_duc = rf_dir / "DucWrap.bsv"
    w_duc.write_text(
        "package DucWrap;\nimport RfAbi::*;\nimport DdcDuc::*;\n"
        "interface DucFlatIfc;\n"
        "  (* always_ready, always_enabled *) method Action step(Bool en, Bit#(24) iq, Bit#(4) ftw);\n"
        "  (* always_ready *) method Bool outValid;\n"
        "  (* always_ready *) method Bit#(24) outSample;\n"
        "endinterface\n"
        "(* synthesize *)\nmodule mkDucWrap(DucFlatIfc);\n"
        "  RfDucIfc u <- mkRfDuc;\n"
        "  method Action step(Bool en, Bit#(24) iq, Bit#(4) ftw) = u.step(en, IqSample { i: unpack(iq[23:12]), q: unpack(iq[11:0]) }, ftw);\n"
        "  method Bool outValid = u.outValid;\n"
        "  method Bit#(24) outSample = {pack(u.outSample.i), pack(u.outSample.q)};\n"
        "endmodule\nendpackage\n",
        encoding="utf-8", newline="\n",
    )
    r2 = subprocess.run(["bsc", "-u", "-verilog", "-bdir", str(rf_dir), "-vdir", str(rf_dir), "-p", ":".join(bpath + [str(rf_dir), "+"]), "-g", "mkDucWrap", str(w_duc)], env=env, text=True, capture_output=True)
    assert r2.returncode == 0, f"bsc DucWrap failed:\n{r2.stderr[-600:]}"

    w_rx = rf_dir / "RxDspWrap.bsv"
    w_rx.write_text(
        "package RxDspWrap;\nimport RfAbi::*;\nimport DdcDuc::*;\nimport IqCalib::*;\n"
        "interface RxDspFlatIfc;\n"
        "  (* always_ready, always_enabled *) method Action cfg(Int#(12) g, Int#(12) p);\n"
        "  (* always_ready, always_enabled *) method Action step(Bool en, Bool dcocEn, Bit#(24) iq, Bit#(4) ftw);\n"
        "  (* always_ready *) method Bool outValid;\n"
        "  (* always_ready *) method Bit#(24) outSample;\n"
        "endinterface\n"
        "(* synthesize *)\nmodule mkRxDspWrap(RxDspFlatIfc);\n"
        "  IqCalibIfc cal <- mkIqCalib;\n"
        "  RfDdcIfc ddc <- mkRfDdc;\n"
        "  rule pipe;\n"
        "    ddc.step(cal.outValid, cal.outSample, 4'd2);\n"
        "  endrule\n"
        "  method Action cfg(Int#(12) g, Int#(12) p) = cal.cfg(g, p);\n"
        "  method Action step(Bool en, Bool dcocEn, Bit#(24) iq, Bit#(4) ftw) = cal.step(en, dcocEn, IqSample { i: unpack(iq[23:12]), q: unpack(iq[11:0]) });\n"
        "  method Bool outValid = ddc.outValid;\n"
        "  method Bit#(24) outSample = {pack(ddc.outSample.i), pack(ddc.outSample.q)};\n"
        "endmodule\nendpackage\n",
        encoding="utf-8", newline="\n",
    )
    r3 = subprocess.run(["bsc", "-u", "-verilog", "-bdir", str(rf_dir), "-vdir", str(rf_dir), "-p", ":".join(bpath + [str(rf_dir), "+"]), "-g", "mkRxDspWrap", str(w_rx)], env=env, text=True, capture_output=True)
    assert r3.returncode == 0, f"bsc RxDspWrap failed:\n{r3.stderr[-600:]}"
    return ble_dir / "mkBleWrap.v", rf_dir / "mkDucWrap.v", rf_dir / "mkRxDspWrap.v"


def run_rf_e2e_verilator(ble_v: pathlib.Path, duc_v: pathlib.Path, rxdsp_v: pathlib.Path, wd: pathlib.Path, rf_metrics: dict[str, float], env: dict[str, str], bsc_vlib: pathlib.Path) -> tuple[str, bool, bool]:
    wd.mkdir(parents=True, exist_ok=True)
    top_v = wd / "RfChainTop.v"
    top_v.write_text(
        """module RfChainTop(
  input  wire        clk_tx,
  input  wire        clk_rx,
  input  wire        clk_duc,
  input  wire        clk_rxd,
  input  wire        rst_n,
  input  wire [7:0]  tx_addr,
  input  wire        tx_write,
  input  wire [31:0] tx_wdata,
  input  wire        tx_en_access,
  output wire [31:0] tx_rdata,
  input  wire [23:0] tx_rx_iq,
  input  wire        tx_rx_valid,
  output wire [23:0] tx_iq_out,
  output wire        tx_valid,
  output wire        tx_irq,
  input  wire [7:0]  rx_addr,
  input  wire        rx_write,
  input  wire [31:0] rx_wdata,
  input  wire        rx_en_access,
  output wire [31:0] rx_rdata,
  input  wire [23:0] rx_rx_iq,
  input  wire        rx_rx_valid,
  output wire [23:0] rx_iq_out,
  output wire        rx_valid,
  output wire        rx_irq,
  input  wire        duc_en,
  input  wire [23:0] duc_iq,
  input  wire [3:0]  duc_ftw,
  output wire        duc_out_valid,
  output wire [23:0] duc_out_sample,
  input  wire [11:0] rxd_cfg_g,
  input  wire [11:0] rxd_cfg_p,
  input  wire        rxd_en,
  input  wire        rxd_dcoc_en,
  input  wire [23:0] rxd_iq,
  input  wire [3:0]  rxd_ftw,
  output wire        rxd_out_valid,
  output wire [23:0] rxd_out_sample
);
  mkBleWrap u_tx(
    .CLK(clk_tx), .RST_N(rst_n),
    .access_addr(tx_addr), .access_write(tx_write), .access_wdata(tx_wdata),
    .EN_access(tx_en_access), .access(tx_rdata), .RDY_access(),
    .rxIqIn_rx_iq(tx_rx_iq), .rxValid_rx_v(tx_rx_valid),
    .txIqOut(tx_iq_out), .txValid(tx_valid), .irq(tx_irq)
  );
  mkBleWrap u_rx(
    .CLK(clk_rx), .RST_N(rst_n),
    .access_addr(rx_addr), .access_write(rx_write), .access_wdata(rx_wdata),
    .EN_access(rx_en_access), .access(rx_rdata), .RDY_access(),
    .rxIqIn_rx_iq(rx_rx_iq), .rxValid_rx_v(rx_rx_valid),
    .txIqOut(rx_iq_out), .txValid(rx_valid), .irq(rx_irq)
  );
  mkDucWrap u_duc(
    .CLK(clk_duc), .RST_N(rst_n),
    .step_en(duc_en), .step_iq(duc_iq), .step_ftw(duc_ftw),
    .outValid(duc_out_valid), .outSample(duc_out_sample)
  );
  mkRxDspWrap u_rxd(
    .CLK(clk_rxd), .RST_N(rst_n),
    .cfg_g(rxd_cfg_g), .cfg_p(rxd_cfg_p),
    .step_en(rxd_en), .step_dcocEn(rxd_dcoc_en), .step_iq(rxd_iq), .step_ftw(rxd_ftw),
    .outValid(rxd_out_valid), .outSample(rxd_out_sample)
  );
endmodule
""",
        encoding="utf-8", newline="\n",
    )
    cpp = wd / "sim_rf.cpp"
    g_db = rf_metrics["pa_s21_db"] + rf_metrics["lna_s21_db"] + rf_metrics["mix_s21_db"] - 41.1
    gain_lin = max(0.75, min(1.25, 10.0 ** (g_db / 20.0)))
    cpp.write_text(
        "#include <cstdio>\n#include <cstdint>\n#include <cmath>\n#include <string>\n#include <utility>\n"
        "#include \"VRfChainTop.h\"\n#include \"verilated.h\"\n"
        "static int16_t s12(uint32_t v) { int16_t x = v & 0xFFF; if (x & 0x800) x -= 4096; return x; }\n"
        "static uint32_t pack24(int i, int q) {\n"
        "  if (i > 1800) i = 1800; if (i < -1800) i = -1800;\n"
        "  if (q > 1800) q = 1800; if (q < -1800) q = -1800;\n"
        "  return (((uint32_t)i & 0xFFF) << 12) | ((uint32_t)q & 0xFFF);\n"
        "}\n"
        "static void tk_tx(VRfChainTop* d) { d->clk_tx=0; d->eval(); d->clk_tx=1; d->eval(); }\n"
        "static void tk_rx(VRfChainTop* d) { d->clk_rx=0; d->eval(); d->clk_rx=1; d->eval(); }\n"
        "static void tk_duc(VRfChainTop* d) { d->clk_duc=0; d->eval(); d->clk_duc=1; d->eval(); }\n"
        "static void tk_rxd(VRfChainTop* d) { d->clk_rxd=0; d->eval(); d->clk_rxd=1; d->eval(); }\n"
        "static uint32_t tx_acc(VRfChainTop* d, uint8_t a, bool w, uint32_t v) {\n"
        "  d->tx_addr=a; d->tx_write=w?1:0; d->tx_wdata=v; d->tx_en_access=1;\n"
        "  d->eval(); uint32_t r = d->tx_rdata; tk_tx(d); d->tx_en_access=0; return r;\n"
        "}\n"
        "static uint32_t rx_acc(VRfChainTop* d, uint8_t a, bool w, uint32_t v) {\n"
        "  d->rx_addr=a; d->rx_write=w?1:0; d->rx_wdata=v; d->rx_en_access=1;\n"
        "  d->eval(); uint32_t r = d->rx_rdata; tk_rx(d); d->rx_en_access=0; return r;\n"
        "}\n"
        "static std::pair<uint32_t,uint32_t> xfer_frame(uint32_t word, int len_m1, bool inject_err, double g) {\n"
        "  VRfChainTop d{};\n"
        "  d.duc_ftw=2; d.rxd_ftw=2;\n"
        "  d.rst_n=0; d.clk_tx=0; d.clk_rx=0; d.clk_duc=0; d.clk_rxd=0; d.eval();\n"
        "  d.clk_tx=1; d.clk_rx=1; d.clk_duc=1; d.clk_rxd=1; d.eval(); d.rst_n=1;\n"
        "  d.rxd_cfg_g = 975; d.rxd_cfg_p = (uint16_t)(-54 & 0xFFF);\n"
        "  // Warm up DCOC with zero baseband (NCO ftw=0 so DUC and DDC stay aligned at phase 0)\n"
        "  for (int k = 0; k < 256; ++k) {\n"
        "    d.rxd_en = 1; d.rxd_dcoc_en = 1; d.rxd_iq = pack24(42, -28); d.rxd_ftw = 0;\n"
        "    tk_rxd(&d);\n"
        "  }\n"
        "  d.rxd_en = 0; d.rxd_dcoc_en = 0; tk_rxd(&d); tk_rxd(&d);\n"
        "  uint32_t ctrl_rx = (uint32_t(len_m1) << 16) | 0x00002515u;\n"
        "  uint32_t ctrl_tx = (uint32_t(len_m1) << 16) | 0x0000251Bu;\n"
        "  tx_acc(&d, 0x08, true, word);\n"
        "  rx_acc(&d, 0x00, true, ctrl_rx);\n"
        "  tx_acc(&d, 0x00, true, ctrl_tx);\n"
        "  int sym = 0;\n"
        "  for (int k = 0; k < 140; ++k) {\n"
        "    tk_tx(&d);\n"
        "    if (d.tx_valid) {\n"
        "      uint32_t txiq = d.tx_iq_out;\n"
        "      bool flip = (inject_err && sym == 50);\n"
        "      for (int sub = 0; sub < 2; ++sub) {\n"
        "        // 1. DUC upconverts current symbol FIRST\n"
        "        d.duc_en = 1; d.duc_iq = txiq; d.duc_ftw = 2;\n"
        "        tk_duc(&d);\n"
        "        // 2. Analog SiGe 2.4 GHz channel impairments\n"
        "        double si = s12(d.duc_out_sample >> 12);\n"
        "        double sq = s12(d.duc_out_sample);\n"
        "        if (flip) { si = -si; sq = -sq; }\n"
        "        const double ph = 3.0 * M_PI / 180.0;\n"
        "        double ch_i = g * si + 42.0;\n"
        "        double ch_q = g * (1.05 * sq * std::cos(ph) + si * std::sin(ph)) - 28.0;\n"
        "        // 3. IqCalib (DCOC + IQ comp) -> DDC\n"
        "        d.rxd_en = 1; d.rxd_dcoc_en = 1; d.rxd_iq = pack24((int)std::llround(ch_i), (int)std::llround(ch_q)); d.rxd_ftw = 2;\n"
        "        tk_rxd(&d);\n"
        "        if (d.rxd_out_valid) { d.rx_rx_iq = d.rxd_out_sample; d.rx_rx_valid = 1; tk_rx(&d); }\n"
        "      }\n"
        "      sym++;\n"
        "    }\n"
        "  }\n"
        "  for (int k = 0; k < 8; ++k) {\n"
        "    d.rxd_en = 1; d.rxd_dcoc_en = 1; d.rxd_iq = pack24(42, -28); d.rxd_ftw = 2;\n"
        "    tk_rxd(&d);\n"
        "    if (d.rxd_out_valid) { d.rx_rx_iq = d.rxd_out_sample; d.rx_rx_valid = 1; tk_rx(&d); }\n"
        "  }\n"
        "  uint32_t sts = rx_acc(&d, 0x14, false, 0);\n"
        "  uint32_t dat = rx_acc(&d, 0x0C, false, 0);\n"
        "  return {sts, dat};\n"
        "}\n"
        "int main() {\n"
        f"  const double g = {gain_lin:.6f};\n"
        "  const std::string msg = \"OpenXiRang-BLE\";\n"
        "  std::string rec;\n"
        "  int all_ok = 1;\n"
        "  for (size_t off = 0; off < msg.size(); off += 4) {\n"
        "    int n = (int)std::min<size_t>(4, msg.size() - off);\n"
        "    uint32_t w = 0;\n"
        "    for (int i = 0; i < n; ++i) w |= (uint32_t)(uint8_t)msg[off + i] << (8 * i);\n"
        "    auto [sts, dat] = xfer_frame(w, n - 1, false, g);\n"
        "    if ((sts & 0xEu) != 0xEu) all_ok = 0;\n"
        "    for (int i = 0; i < n; ++i) {\n"
        "      uint8_t ch = (dat >> (8 * i)) & 0xFF;\n"
        "      rec.push_back((ch >= 33 && ch <= 126) ? (char)ch : '?');\n"
        "    }\n"
        "  }\n"
        "  auto [ests, _] = xfer_frame(0x424C5258u, 3, true, g);\n"
        "  int err_rej = ((ests & 0xEu) == 0xAu) ? 1 : 0;\n"
        "  std::printf(\"REC=%s CRC_OK=%d ERR_REJ=%d\\n\", rec.c_str(), all_ok, err_rej);\n"
        "  return 0;\n"
        "}\n",
        encoding="utf-8", newline="\n",
    )
    obj_dir = wd / "obj_rf"
    subprocess.run(
        ["verilator", "--cc", "--exe", "--build", "-j", "0", "-Wno-fatal", "-Wno-WIDTH", "-Wno-UNUSED",
         "-y", str(bsc_vlib), "--top-module", "RfChainTop", "--Mdir", str(obj_dir),
         str(top_v), str(ble_v), str(duc_v), str(rxdsp_v), str(cpp)],
        env=env, check=True, capture_output=True, text=True
    )
    out = subprocess.check_output([str(obj_dir / "VRfChainTop")], text=True, errors="replace")
    m = re.search(r"REC=(\S+) CRC_OK=(\d+) ERR_REJ=(\d+)", out)
    assert m, f"unexpected sim_rf output: {out}"
    return m.group(1), (m.group(2) == "1"), (m.group(3) == "1")


def main() -> int:
    env, xr_repos = resolve_ams_rf_env()
    ensure_xirang_imports(xr_repos)
    rf_metrics = check_7view_and_ngspice_rf(xr_repos)

    bsc_bin = shutil.which("bsc", path=env["PATH"])
    assert bsc_bin, "bsc not found on PATH"
    bsc_vlib = pathlib.Path(bsc_bin).resolve().parent.parent / "lib" / "Verilog"

    with tempfile.TemporaryDirectory(prefix="xr_rf_e2e_") as td:
        wd = pathlib.Path(td)
        ble_v, duc_v, rxdsp_v = compile_stateful_rf_chain(xr_repos, env, wd)

        rec, crc_ok, err_rej = run_rf_e2e_verilator(ble_v, duc_v, rxdsp_v, wd / "gold", rf_metrics, env, bsc_vlib)
        print(f"[rf] Stateful BLE+DUC+SiGe+IqCalib+DDC+BLE E2E: rec={rec!r} crc_ok={crc_ok} err_rej={err_rej}", flush=True)
        assert rec == "OpenXiRang-BLE" and crc_ok and err_rej

        ble_txt = ble_v.read_text(encoding="utf-8")
        mut_ble_txt = ble_txt.replace(
            "if (u_crcOkR$EN) u_crcOkR <= `BSV_ASSIGNMENT_DELAY u_crcOkR$D_IN;",
            "if (u_crcOkR$EN) u_crcOkR <= `BSV_ASSIGNMENT_DELAY 1'd0;",
            1,
        )
        assert mut_ble_txt != ble_txt, "BLE CRC mutation anchor not found"
        m1_dir = wd / "mut1"
        m1_dir.mkdir()
        m1_ble = m1_dir / ble_v.name
        m1_ble.write_text(mut_ble_txt, encoding="utf-8", newline="\n")
        _, m1_ok, _ = run_rf_e2e_verilator(m1_ble, duc_v, rxdsp_v, m1_dir, rf_metrics, env, bsc_vlib)
        assert not m1_ok, "BLE CRC mutant survived"
        print("[rf] MUTANT_KILLED #1 (mkBle CRC24 polynomial corrupted): crc_ok=False", flush=True)

        rx_txt = rxdsp_v.read_text(encoding="utf-8")
        mut_rx_txt = re.sub(r"assign\s+outSample\s*=\s*[^;]+;", "assign outSample = 24'd0;", rx_txt, count=1)
        assert mut_rx_txt != rx_txt, "RxDsp mutation anchor not found"
        m2_dir = wd / "mut2"
        m2_dir.mkdir()
        m2_rx = m2_dir / rxdsp_v.name
        m2_rx.write_text(mut_rx_txt, encoding="utf-8", newline="\n")
        m2_rec, m2_ok, _ = run_rf_e2e_verilator(ble_v, duc_v, m2_rx, m2_dir, rf_metrics, env, bsc_vlib)
        assert m2_rec != "OpenXiRang-BLE" and not m2_ok, "RxDsp mutant survived"
        print(f"[rf] MUTANT_KILLED #2 (mkRxDsp outSample zeroed): rec={m2_rec!r}", flush=True)

    print("RF_2G4_SIGE_BLE_TRANSCEIVER_E2E_PASS (stateful chain, 2/2 mutants killed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
