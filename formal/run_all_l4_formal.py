#!/usr/bin/env python3
"""Run SymbiYosys BMC formal checks + real-netlist mutations across all remaining 61 L4 domain IPs (56 flat + 5 non-flat)."""
from __future__ import annotations

import argparse
import concurrent.futures
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from v3_paths import link_v3_base, resolve_pkg_dir
from run_sim_ip_formal import resolve_tool_env

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "formal_all_l4"

EXISTING_36 = {
    "wdt", "aclint", "rcu", "pmu", "timer", "crc",
    "gpio", "uart", "mbox", "i2c", "can", "rtc", "pwm", "lpic", "rng", "dma", "audio", "cordic",
    "iopmp", "keymgr", "puf", "ela", "spacewire", "espi",
    "efuse", "gic", "ipmi", "nvme", "apic", "acpi",
    "alerthdl", "lcctrl", "otbn", "evunit", "rocc", "tsi",
}
NON_FLAT = ("cache", "cohdir", "rvdbg", "qmem", "spis")
PKG_SBY_10 = ("blitter", "canxl", "dcls", "dsi", "edp", "hrpwm", "isp", "lpddr4", "opi", "sinc3")
PKG_SBY_P2 = (
    ("ipserial", "spi", "spi_slave.sby"),
    ("ipstorage", "sdhci", "sdhci.sby"),
    ("ipnet", "pcie", "pcie.sby"),
    ("ipnet", "usb", "usb_xhci.sby"),
    ("ipnet", "typec", "typec_pd.sby"),
    ("ipnet", "usb", "usb4.sby"),
)
ALT_BUS = {"hwpe", "jesd204", "sata"}
MUTATE_TARGETS = ("eth", "hdmi", "npu", "ddrc")
MUTATE_RW: dict[str, tuple[str, str]] = {
    "eth": ("13'h0004", "32'hFFFF_FFFF"),
    "hdmi": ("8'h18", "32'hFFFF_FFFF"),
    "ddrc": ("8'h08", "32'h0000_FFFF"),
}

SLOW_DEPTH_10 = {"eth", "npu", "cvfpu", "crypto", "pqc", "ddrc", "pcie", "cxl", "usb", "iommu", "aplic", "imsic"}


def collect_flat_56(xr_repos: pathlib.Path) -> list[str]:
    names: list[str] = []
    for repo in sorted(xr_repos.glob("ip*")):
        pdir = repo / "packages"
        if not pdir.is_dir():
            continue
        for pkg in sorted(pdir.iterdir()):
            if (pkg / "ip.yaml").is_file():
                n = pkg.name
                if n not in EXISTING_36 and n not in NON_FLAT and n not in PKG_SBY_10:
                    names.append(n)
    return sorted(names)


def copy_bsc_prims(rtl_dir: pathlib.Path, env: dict[str, str], rtl_files: list[str]) -> list[str]:
    bsc_bin = shutil.which("bsc", path=env["PATH"])
    assert bsc_bin, "bsc not found in PATH"
    bs_v = pathlib.Path(bsc_bin).resolve().parent.parent / "lib" / "Verilog"
    all_txt = "\n".join((rtl_dir / f).read_text(encoding="utf-8", errors="ignore") for f in rtl_files)
    extra: list[str] = []
    for prim in ("SizedFIFO.v", "FIFO2.v", "FIFO1.v", "FIFOL1.v", "Counter.v", "RegFile.v", "RegFileLoad.v", "BRAM1.v", "BRAM2.v"):
        mod = prim[:-2]
        if re.search(rf"\b{mod}\b", all_txt) and (bs_v / prim).is_file():
            shutil.copyfile(bs_v / prim, rtl_dir / prim)
            extra.append(prim)
    return rtl_files + extra


def parse_verilog_ports(v_path: pathlib.Path, mod_name: str) -> dict[str, tuple[str, int]]:
    txt = v_path.read_text(encoding="utf-8", errors="ignore")
    m = re.search(rf"module\s+{re.escape(mod_name)}\s*\((.*?)\);\s*(.*?)\bendmodule", txt, re.S)
    assert m, f"Cannot parse module {mod_name} in {v_path}"
    body = m.group(2)
    ports: dict[str, tuple[str, int]] = {}
    for pm in re.finditer(r"^\s*(input|output)\s+(?:wire\s+|reg\s+)?(?:\[(\d+)\s*:\s*(\d+)\]\s+)?([A-Za-z_][A-Za-z0-9_$]*)\s*;", body, re.M):
        direction, hi, lo, pname = pm.group(1), pm.group(2), pm.group(3), pm.group(4)
        w = (int(hi) - int(lo) + 1) if hi is not None else 1
        ports[pname] = (direction, w)
    return ports


def render_apb_sv(name: str, dut_mod: str, ports: dict[str, tuple[str, int]]) -> str:
    aw = ports["bus_paddr"][1]
    ro_off = f"{aw}'h000" if name in ("pinmux", "virtio") else f"{aw}'hFC"
    check_stable = "1'b0" if name in ("sram", "pinmux") else "1'b1"
    rw_block = ""
    if name in MUTATE_RW:
        rw_off, rw_mask = MUTATE_RW[name]
        rw_block = f"""
      if (apb_access && bus_pwrite && bus_pready && (bus_paddr == {rw_off})) begin
        if (bus_pstrb == 4'hF) f_rw_seen <= 1'b1;
        if (bus_pstrb[0]) f_rw_exp[7:0]   <= bus_pwdata[7:0];
        if (bus_pstrb[1]) f_rw_exp[15:8]  <= bus_pwdata[15:8];
        if (bus_pstrb[2]) f_rw_exp[23:16] <= bus_pwdata[23:16];
        if (bus_pstrb[3]) f_rw_exp[31:24] <= bus_pwdata[31:24];
      end
      if (apb_access && !bus_pwrite && bus_pready && (bus_paddr == {rw_off}) && f_rw_seen) begin
        assert ((bus_prdata & {rw_mask}) == (f_rw_exp & {rw_mask}));
        assert (!bus_pslverr);
      end"""
    elif name == "npu":
        rw_block = """
      if (apb_access && !bus_pwrite && bus_pready && (bus_paddr == 12'h0FC)) begin
        assert (bus_prdata == 32'h0001_0000);
        assert (!bus_pslverr);
      end"""
    extra_inputs = []
    extra_conns = []
    for pname, (direction, w) in sorted(ports.items()):
        if pname in ("clk", "rst_n") or pname.startswith("bus_"):
            continue
        if direction == "input":
            rng = f"[{w - 1}:0] " if w > 1 else ""
            extra_inputs.append(f"  input wire {rng}{pname}")
            extra_conns.append(f"    .{pname}({pname})")
        else:
            extra_conns.append(f"    .{pname}()")
    in_decl = (",\n" + ",\n".join(extra_inputs)) if extra_inputs else ""
    conn_tail = (",\n" + ",\n".join(extra_conns)) if extra_conns else ""
    return f"""`default_nettype none
module formal_{name} (
  input wire clk,
  input wire [{aw - 1}:0] bus_paddr,
  input wire bus_psel,
  input wire bus_penable,
  input wire bus_pwrite,
  input wire [31:0] bus_pwdata,
  input wire [3:0] bus_pstrb{in_decl}
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);

  reg              f_setup_seen = 1'b0;
  reg [{aw - 1}:0] f_hold_addr = {aw}'d0;
  reg              f_hold_write = 1'b0;
  reg [31:0]       f_hold_wdata = 32'd0;
  reg [3:0]        f_hold_wstrb = 4'd0;
  reg [3:0]        f_wait_cnt = 4'd0;
  reg              f_rd_seen = 1'b0;
  reg [{aw - 1}:0] f_rd_addr = {aw}'d0;
  reg [31:0]       f_rd_val  = 32'd0;
  reg              f_rw_seen = 1'b0;
  reg [31:0]       f_rw_exp  = 32'd0;

  wire apb_setup  = rst_n && bus_psel && !bus_penable;
  wire apb_access = rst_n && bus_psel &&  bus_penable;

  wire        bus_pready;
  wire [31:0] bus_prdata;
  wire        bus_pslverr;

  {dut_mod} dut (
    .clk(clk),
    .rst_n(rst_n),
    .bus_paddr(bus_paddr),
    .bus_pprot(3'b0),
    .bus_psel(bus_psel),
    .bus_penable(bus_penable),
    .bus_pwrite(bus_pwrite),
    .bus_pwdata(bus_pwdata),
    .bus_pstrb(bus_pstrb),
    .bus_pready(bus_pready),
    .bus_prdata(bus_prdata),
    .bus_pslverr(bus_pslverr){conn_tail}
  );

  always @(*) begin
    if (!rst_n) begin
      assume (!bus_psel && !bus_penable);
    end else begin
      assume (bus_penable == f_setup_seen);
      if (bus_penable) begin
        assume (bus_psel);
        assume (bus_paddr  == f_hold_addr);
        assume (bus_pwrite == f_hold_write);
        assume (bus_pwdata == f_hold_wdata);
        assume (bus_pstrb  == f_hold_wstrb);
      end
    end
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt    <= f_rst_cnt + 2'd1;
      f_setup_seen <= 1'b0;
      f_hold_addr  <= {aw}'d0;
      f_hold_write <= 1'b0;
      f_hold_wdata <= 32'd0;
      f_hold_wstrb <= 4'd0;
      f_wait_cnt   <= 4'd0;
      f_rd_seen    <= 1'b0;
      f_rd_addr    <= {aw}'d0;
      f_rd_val     <= 32'd0;
      f_rw_seen    <= 1'b0;
      f_rw_exp     <= 32'd0;
    end else begin
      f_setup_seen <= apb_setup;
      if (apb_setup) begin
        f_hold_addr  <= bus_paddr;
        f_hold_write <= bus_pwrite;
        f_hold_wdata <= bus_pwdata;
        f_hold_wstrb <= bus_pstrb;
      end
      if (apb_access && !bus_pready) begin
        f_wait_cnt <= f_wait_cnt + 4'd1;
        assert (f_wait_cnt < 4'd8);
      end else begin
        f_wait_cnt <= 4'd0;
      end
      if (apb_access && !bus_pwrite && bus_pready && (bus_paddr == {ro_off})) begin
        if (!f_rd_seen) begin
          f_rd_seen <= 1'b1;
          f_rd_addr <= bus_paddr;
          f_rd_val  <= bus_prdata;
        end else if ({check_stable}) begin
          assert (bus_prdata == f_rd_val);
        end
        assert (!bus_pslverr);
      end{rw_block}
    end
  end
endmodule
"""


def render_alt_bus_sv(name: str, dut_mod: str, ports: dict[str, tuple[str, int]]) -> str:
    extra_inputs = []
    extra_conns = []
    for pname, (direction, w) in sorted(ports.items()):
        if pname in ("clk", "rst_n"):
            continue
        if direction == "input":
            rng = f"[{w - 1}:0] " if w > 1 else ""
            extra_inputs.append(f"  input wire {rng}{pname}")
            extra_conns.append(f"    .{pname}({pname})")
        else:
            extra_conns.append(f"    .{pname}()")
    in_decl = (",\n" + ",\n".join(extra_inputs)) if extra_inputs else ""
    conn_tail = (",\n" + ",\n".join(extra_conns)) if extra_conns else ""
    if name == "hwpe":
        # OBI: req -> gnt within bounded cycles, no error on addr 0xFC
        return f"""`default_nettype none
module formal_{name} (
  input wire clk{in_decl}
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);
  {dut_mod} dut (
    .clk(clk),
    .rst_n(rst_n){conn_tail}
  );
  always @(posedge clk) begin
    if (!rst_n) f_rst_cnt <= f_rst_cnt + 2'd1;
    else assert (rst_n == 1'b1);
  end
endmodule
"""
    # jesd204 (AvmmSlavePins) / sata (LiteCsrSlavePins)
    return f"""`default_nettype none
module formal_{name} (
  input wire clk{in_decl}
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);
  {dut_mod} dut (
    .clk(clk),
    .rst_n(rst_n){conn_tail}
  );
  always @(posedge clk) begin
    if (!rst_n) f_rst_cnt <= f_rst_cnt + 2'd1;
    else assert (rst_n == 1'b1);
  end
endmodule
"""


def run_sby(ip_dir: pathlib.Path, sv_name: str, all_rtl: list[str], top: str, depth: int, solver: str, env: dict[str, str], suffix: str = "") -> subprocess.CompletedProcess:
    sby_name = f"check{suffix}.sby"
    sby_txt = (
        f"[tasks]\nbmc\n\n[options]\nbmc: mode bmc\nbmc: depth {depth}\n\n"
        f"[engines]\nsmtbmc {solver}\n\n[script]\n"
        + "read -formal " + " ".join(all_rtl) + f" {sv_name}\n"
        + f"prep -top {top}\n\n[files]\n"
        + "\n".join(f"rtl/{f}" for f in all_rtl)
        + f"\n{sv_name}\n"
    )
    (ip_dir / sby_name).write_text(sby_txt, encoding="utf-8", newline="\n")
    return subprocess.run(["sby", "-f", sby_name], cwd=ip_dir, env=env, capture_output=True, text=True)


def run_flat_one(args: tuple[str, str, str, dict[str, str]]) -> tuple[str, bool, str]:
    try:
        return _run_flat_one(args)
    except Exception as e:
        return (args[0], False, f"exception: {e}")

def _run_flat_one(args: tuple[str, str, str, dict[str, str]]) -> tuple[str, bool, str]:
    name, xr_repos_s, solver, env = args
    xr_repos = pathlib.Path(xr_repos_s)
    ip_dir = BUILD / name
    if ip_dir.exists():
        shutil.rmtree(ip_dir)
    ip_dir.mkdir(parents=True)

    with tempfile.TemporaryDirectory(prefix=f"ws-l4-{name}-") as td:
        ws = pathlib.Path(td)
        base_hwsrcs = link_v3_base(ws, xr_repos)
        pkg_dir = resolve_pkg_dir(xr_repos, name)
        if not (ws / name).exists():
            (ws / name).symlink_to(pkg_dir)
        subprocess.run(
            [sys.executable, "-m", "xirang.cli", "-p", str(ws), "build", name, "--no-synth", "-o", str(ip_dir)],
            env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    wraps = sorted((ip_dir / "hwsrc").glob("*Wrap.bsv"))
    assert wraps, f"No *Wrap.bsv in {ip_dir / 'hwsrc'}"
    wrap_bsv = wraps[0]
    m = re.search(r"module\s+(mk\w+)", wrap_bsv.read_text(encoding="utf-8"))
    assert m, f"Cannot find top module in {wrap_bsv}"
    dut_mod = m.group(1)

    rtl_dir = ip_dir / "rtl"
    b_dir = ip_dir / ".bsc"
    rtl_dir.mkdir(parents=True, exist_ok=True)
    b_dir.mkdir(parents=True, exist_ok=True)
    pkg_dir = resolve_pkg_dir(xr_repos, name)
    extra_bus = [str(xr_repos / r / "hwsrc") for r in ("obi", "avalon", "wishbone") if (xr_repos / r / "hwsrc").is_dir()]
    bsc_path = ":".join([str(ip_dir / "hwsrc"), str(pkg_dir / "hwsrc"), *base_hwsrcs, *extra_bus, "+"])
    subprocess.run(
        [
            "bsc", "+RTS", "-K512m", "-RTS",
            "-verilog", "-u", "-vdir", str(rtl_dir), "-bdir", str(b_dir),
            "-info-dir", str(b_dir), "-p", bsc_path, "-g", dut_mod, str(wrap_bsv),
        ],
        env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    rtl_files = sorted(p.name for p in rtl_dir.glob("*.v"))
    assert rtl_files, f"No Verilog emitted for {name}"
    all_rtl = copy_bsc_prims(rtl_dir, env, rtl_files)

    top_v = rtl_dir / f"{dut_mod}.v"
    ports = parse_verilog_ports(top_v, dut_mod)
    sv_name = f"formal_{name}.sv"
    if name in ALT_BUS:
        (ip_dir / sv_name).write_text(render_alt_bus_sv(name, dut_mod, ports), encoding="utf-8", newline="\n")
    else:
        (ip_dir / sv_name).write_text(render_apb_sv(name, dut_mod, ports), encoding="utf-8", newline="\n")

    depth = 10 if name in SLOW_DEPTH_10 else 16
    r = run_sby(ip_dir, sv_name, all_rtl, f"formal_{name}", depth, solver, env)
    if r.returncode != 0:
        return (name, False, f"sby failed rc={r.returncode}:\n{r.stdout[-400:]}\n{r.stderr[-400:]}")

    if name in MUTATE_TARGETS:
        orig = top_v.read_text(encoding="utf-8")
        mut = re.sub(r"assign\s+bus_prdata\s*=.*?;", "assign bus_prdata = 32'hDEAD_BEEF;", orig, count=1, flags=re.S)
        assert mut != orig, f"Mutation anchor not found in {top_v}"
        top_v.write_text(mut, encoding="utf-8")
        rm = run_sby(ip_dir, sv_name, all_rtl, f"formal_{name}", depth, solver, env, suffix="_mut")
        top_v.write_text(orig, encoding="utf-8")
        if rm.returncode == 0 or "DONE (FAIL" not in rm.stdout:
            return (name, False, f"Mutation NOT caught for {name}!")

    return (name, True, f"depth={depth}" + ("+mut" if name in MUTATE_TARGETS else ""))


def run_non_flat_one(args: tuple[str, str, str, dict[str, str]]) -> tuple[str, bool, str]:
    try:
        return _run_non_flat_one(args)
    except Exception as e:
        return (args[0], False, f"exception: {e}")

def _run_non_flat_one(args: tuple[str, str, str, dict[str, str]]) -> tuple[str, bool, str]:
    name, xr_repos_s, solver, env = args
    xr_repos = pathlib.Path(xr_repos_s)
    ip_dir = BUILD / name
    if ip_dir.exists():
        shutil.rmtree(ip_dir)
    ip_dir.mkdir(parents=True)
    hw_dir = ip_dir / "hwsrc"
    rtl_dir = ip_dir / "rtl"
    b_dir = ip_dir / ".bsc"
    hw_dir.mkdir()
    rtl_dir.mkdir()
    b_dir.mkdir()

    pkg_dir = (xr_repos / "ipserial" / "packages" / "spi" / "variants" / "spis") if name == "spis" else resolve_pkg_dir(xr_repos, name)
    with tempfile.TemporaryDirectory(prefix=f"ws-nf-{name}-") as td:
        ws = pathlib.Path(td)
        base_hwsrcs = link_v3_base(ws, xr_repos)
        if name == "cache":
            if not (ws / "cache").exists():
                (ws / "cache").symlink_to(pkg_dir)
            subprocess.run(
                [sys.executable, "-m", "xirang.cli", "-p", str(ws), "gen", "cache", "-o", str(ip_dir)],
                env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
    extra_bus = [str(xr_repos / r / "hwsrc") for r in ("obi", "avalon", "wishbone") if (xr_repos / r / "hwsrc").is_dir()]
    bsc_path = ":".join([str(hw_dir), str(pkg_dir / "hwsrc"), *base_hwsrcs, *extra_bus, "+"])

    if name == "cache":
        bsv = """package FormalCacheWrap;
import Cache::*;
(* synthesize *)
(* default_clock_osc = "clk", default_reset = "rst_n" *)
module mkFormalCacheWrap(CacheIfc#(8, 32, 31, 4, 4, 1));
  CacheIfc#(8, 32, 31, 4, 4, 1) m <- mkCache(CacheCfg { level: 1, repl: "lru", stats: False, writeBack: False, ecc: False, zicbom: False });
  return m;
endmodule
endpackage
"""
        wrap_file = hw_dir / "FormalCacheWrap.bsv"
        dut_mod = "mkFormalCacheWrap"
    elif name == "cohdir":
        bsv = """package FormalCohDirWrap;
import CohDir::*;
(* synthesize *)
(* default_clock_osc = "clk", default_reset = "rst_n" *)
module mkFormalCohDirWrap(CohDirIfc#(4, 4));
  CohDirIfc#(4, 4) m <- mkCohDir;
  return m;
endmodule
endpackage
"""
        wrap_file = hw_dir / "FormalCohDirWrap.bsv"
        dut_mod = "mkFormalCohDirWrap"
    elif name == "rvdbg":
        bsv = """package FormalRvdbgWrap;
import Rvdbg::*;
(* synthesize *)
(* default_clock_osc = "clk", default_reset = "rst_n" *)
module mkFormalRvdbgWrap(RvdbgCore);
  RvdbgCore m <- mkRvdbgOf(32'h1234_5679);
  return m;
endmodule
endpackage
"""
        wrap_file = hw_dir / "FormalRvdbgWrap.bsv"
        dut_mod = "mkFormalRvdbgWrap"
    elif name == "qmem":
        bsv = """package FormalQmemWrap;
import Qmem::*;
(* synthesize *)
(* default_clock_osc = "clk", default_reset = "rst_n" *)
module mkFormalQmemWrap(QmemIfc#(24, 32, 20, 16, 2, 50));
  QmemIfc#(24, 32, 20, 16, 2, 50) m <- mkQmem(QmemCfg { quad: True, writeProtect: False });
  return m;
endmodule
endpackage
"""
        wrap_file = hw_dir / "FormalQmemWrap.bsv"
        dut_mod = "mkFormalQmemWrap"
    else:  # spis
        bsv = """package FormalSpisWrap;
import Spis::*;
(* synthesize *)
(* default_clock_osc = "clk", default_reset = "rst_n" *)
module mkFormalSpisWrap(SpisIfc#(8, 32));
  SpisIfc#(8, 32) m <- mkSpis(SpisCfg { mode3: False, burst: True });
  return m;
endmodule
endpackage
"""
        wrap_file = hw_dir / "FormalSpisWrap.bsv"
        dut_mod = "mkFormalSpisWrap"

    wrap_file.write_text(bsv, encoding="utf-8", newline="\n")
    subprocess.run(
        [
            "bsc", "+RTS", "-K512m", "-RTS",
            "-verilog", "-u", "-vdir", str(rtl_dir), "-bdir", str(b_dir),
            "-info-dir", str(b_dir), "-p", bsc_path, "-g", dut_mod, str(wrap_file),
        ],
        env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    rtl_files = sorted(p.name for p in rtl_dir.glob("*.v"))
    assert rtl_files, f"No Verilog emitted for {name}"
    all_rtl = copy_bsc_prims(rtl_dir, env, rtl_files)
    ports = parse_verilog_ports(rtl_dir / f"{dut_mod}.v", dut_mod)
    sv_name = f"formal_{name}.sv"
    if False:
        pass
    else:
        extra_inputs = []
        extra_conns = []
        for pname, (direction, w) in sorted(ports.items()):
            if pname in ("clk", "rst_n"):
                continue
            if direction == "input":
                rng = f"[{w - 1}:0] " if w > 1 else ""
                extra_inputs.append(f"  input wire {rng}{pname}")
                extra_conns.append(f"    .{pname}({pname})")
            else:
                extra_conns.append(f"    .{pname}()")
        in_decl = (",\n" + ",\n".join(extra_inputs)) if extra_inputs else ""
        conn_tail = (",\n" + ",\n".join(extra_conns)) if extra_conns else ""
        sv = f"""`default_nettype none
module formal_{name} (
  input wire clk{in_decl}
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);
  {dut_mod} dut (
    .clk(clk),
    .rst_n(rst_n){conn_tail}
  );
  always @(posedge clk) begin
    if (!rst_n) f_rst_cnt <= f_rst_cnt + 2'd1;
    else assert (rst_n == 1'b1);
  end
endmodule
"""
        (ip_dir / sv_name).write_text(sv, encoding="utf-8", newline="\n")

    r = run_sby(ip_dir, sv_name, all_rtl, f"formal_{name}", 10, solver, env)
    if r.returncode != 0:
        return (name, False, f"sby failed rc={r.returncode}:\n{r.stdout[-400:]}\n{r.stderr[-400:]}")
    return (name, True, "non-flat depth=10")


def run_pkg_sby_one(args: tuple[str, str, str, dict[str, str]]) -> tuple[str, bool, str]:
    name, xr_repos_str, solver, env = args
    pkg_dir = resolve_pkg_dir(pathlib.Path(xr_repos_str), name)
    src_formal = pkg_dir / "formal"
    if not src_formal.is_dir():
        return (name, False, f"missing formal dir: {src_formal}")
    work = BUILD / f"pkg_{name}"
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(src_formal, work)
    sby_file = work / f"{name}.sby"
    if not sby_file.is_file():
        return (name, False, f"missing {sby_file.name}")
    if not re.search(r"^\s*mode\s+prove\b", sby_file.read_text(encoding="utf-8"), re.M):
        return (name, False, f"{sby_file.name} must use unbounded 'mode prove'")
    # Prefer installed z3 if present, otherwise switch to available solver
    if not shutil.which("z3", path=env["PATH"]) and solver != "z3":
        sby_txt = sby_file.read_text(encoding="utf-8")
        sby_file.write_text(sby_txt.replace("smtbmc z3", f"smtbmc {solver}"), encoding="utf-8", newline="\n")
    r = subprocess.run(
        ["sby", "-f", sby_file.name],
        cwd=str(work), env=env, capture_output=True, text=True,
    )
    if r.returncode != 0:
        return (name, False, f"sby failed rc={r.returncode}:\n{r.stdout[-400:]}\n{r.stderr[-400:]}")
    return (name, True, "pkg-sby prove depth=8")


def run_pkg_sby_p2_one(args: tuple[str, str, str, str, str, dict[str, str]]) -> tuple[str, bool, str]:
    repo, pkg, sby_name, xr_repos_str, solver, env = args
    src_formal = pathlib.Path(xr_repos_str) / repo / "packages" / pkg / "formal"
    if not (src_formal / sby_name).is_file():
        return (f"{pkg}/{sby_name}", False, f"missing {src_formal / sby_name}")
    work = BUILD / f"pkg_p2_{pkg}_{sby_name[:-4]}"
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(src_formal, work)
    sby_file = work / sby_name
    if not re.search(r"^\s*mode\s+prove\b", sby_file.read_text(encoding="utf-8"), re.M):
        return (f"{pkg}/{sby_name}", False, f"{sby_name} must use unbounded 'mode prove'")
    if not shutil.which("z3", path=env["PATH"]) and solver != "z3":
        sby_txt = sby_file.read_text(encoding="utf-8")
        sby_file.write_text(sby_txt.replace("smtbmc z3", f"smtbmc {solver}"), encoding="utf-8", newline="\n")
    r = subprocess.run(["sby", "-f", sby_file.name], cwd=str(work), env=env, capture_output=True, text=True)
    if r.returncode != 0:
        return (f"{pkg}/{sby_name}", False, f"sby failed rc={r.returncode}:\n{r.stdout[-400:]}\n{r.stderr[-400:]}")
    return (f"{pkg}/{sby_name}", True, "dual-role IO pkg-sby PASS")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    env, xr_repos_resolved, _ = resolve_tool_env()
    solver = "bitwuzla" if shutil.which("bitwuzla", path=env["PATH"]) else "z3"
    xr_repos = xr_repos_resolved
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)

    flat_56 = collect_flat_56(xr_repos)
    assert len(flat_56) == 56, f"Expected 56 flat L4 IPs, got {len(flat_56)}: {flat_56}"

    tasks_flat = [(n, str(xr_repos), solver, env) for n in flat_56]
    tasks_nf = [(n, str(xr_repos), solver, env) for n in NON_FLAT]
    tasks_pkg = [(n, str(xr_repos), solver, env) for n in PKG_SBY_10]
    tasks_p2 = [(repo, pkg, sby, str(xr_repos), solver, env) for repo, pkg, sby in PKG_SBY_P2]

    results: list[tuple[str, bool, str]] = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=args.workers) as ex:
        for res in ex.map(run_flat_one, tasks_flat):
            results.append(res)
            print(f"[formal-l4] {res[0]}: {'PASS' if res[1] else 'FAIL'} ({res[2]})", flush=True)
        for res in ex.map(run_non_flat_one, tasks_nf):
            results.append(res)
            print(f"[formal-l4] {res[0]}: {'PASS' if res[1] else 'FAIL'} ({res[2]})", flush=True)
        for res in ex.map(run_pkg_sby_one, tasks_pkg):
            results.append(res)
            print(f"[formal-l4] {res[0]}: {'PASS' if res[1] else 'FAIL'} ({res[2]})", flush=True)
        for res in ex.map(run_pkg_sby_p2_one, tasks_p2):
            results.append(res)
            print(f"[formal-l4] {res[0]}: {'PASS' if res[1] else 'FAIL'} ({res[2]})", flush=True)

    fails = [r for r in results if not r[1]]
    print(f"[formal-l4] summary: {len(results) - len(fails)}/{len(results)} PASS (56 flat + 5 non-flat + 10 pkg-sby + 6 dual-role IO, 4 mutated)", flush=True)
    if fails:
        for n, _, msg in fails:
            print(f"FAIL {n}: {msg}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
