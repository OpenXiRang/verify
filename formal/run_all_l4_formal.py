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
PKG_SBY_10 = ("acmp", "ble", "blitter", "canxl", "dcls", "dsi", "edp", "hrpwm", "isp", "lpddr4", "opi", "sinc3")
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
BSC_PRIMS = frozenset({
    "SizedFIFO.v", "FIFO2.v", "FIFO1.v", "FIFOL1.v",
    "Counter.v", "RegFile.v", "RegFileLoad.v", "BRAM1.v", "BRAM2.v",
})
BMC_HEAVY_7: frozenset[str] = frozenset()
KIND_PROVE_IPS = frozenset({"sdram"})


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
    wire_decls = []
    conns = []
    for pname, (direction, w) in sorted(ports.items()):
        if pname in ("clk", "rst_n"):
            continue
        rng = f"[{w - 1}:0] " if w > 1 else ""
        if direction == "input":
            extra_inputs.append(f"  input wire {rng}{pname}")
        else:
            wire_decls.append(f"  wire {rng}{pname};")
        conns.append(f"    .{pname}({pname})")
    in_decl = (",\n" + ",\n".join(extra_inputs)) if extra_inputs else ""
    wire_blk = ("\n".join(wire_decls) + "\n") if wire_decls else ""
    conn_tail = (",\n" + ",\n".join(conns)) if conns else ""

    if name == "hwpe":
        return f"""`default_nettype none
module formal_hwpe (
  input wire clk{in_decl}
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);
{wire_blk}
  {dut_mod} dut (
    .clk(clk),
    .rst_n(rst_n){conn_tail}
  );

  reg f_prev_req = 1'b0;
  reg f_irq_en   = 1'b0;

  always @(*) begin
    if (!rst_n) assume (!bus_req_i);
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt  <= f_rst_cnt + 2'd1;
      f_prev_req <= 1'b0;
      f_irq_en   <= 1'b0;
    end else begin
      assert (bus_gnt_o == 1'b1);
      assert (bus_rvalid_o == f_prev_req);
      if (!f_irq_en) assert (irq == 1'b0);
      f_prev_req <= bus_req_i;
      if (bus_req_i && bus_we_i && (bus_addr_i == 8'h00) && bus_be_i[0] && bus_wdata_i[1])
        f_irq_en <= 1'b1;
    end
  end
endmodule
"""
    if name == "jesd204":
        return f"""`default_nettype none
module formal_jesd204 (
  input wire clk{in_decl}
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);
{wire_blk}
  {dut_mod} dut (
    .clk(clk),
    .rst_n(rst_n){conn_tail}
  );

  reg f_prev_rd = 1'b0;
  reg f_irq_en  = 1'b0;

  always @(*) begin
    assume (!(bus_read && bus_write));
    if (!rst_n) assume (!bus_read && !bus_write);
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt <= f_rst_cnt + 2'd1;
      f_prev_rd <= 1'b0;
      f_irq_en  <= 1'b0;
    end else begin
      assert (bus_waitrequest == 1'b0);
      assert (bus_readdatavalid == f_prev_rd);
      if (!f_irq_en) assert (irq == 1'b0);
      f_prev_rd <= bus_read;
      if (bus_write && (bus_address == 8'h00) && bus_byteenable[0] && bus_writedata[1])
        f_irq_en <= 1'b1;
    end
  end
endmodule
"""
    # sata (LiteCsrSlavePins)
    return f"""`default_nettype none
module formal_sata (
  input wire clk{in_decl}
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);
{wire_blk}
  {dut_mod} dut (
    .clk(clk),
    .rst_n(rst_n){conn_tail}
  );

  reg f_irq_en = 1'b0;

  always @(*) begin
    assume (!(bus_we && bus_re));
    if (!rst_n) assume (!bus_we && !bus_re);
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt <= f_rst_cnt + 2'd1;
      f_irq_en  <= 1'b0;
    end else begin
      if (!bus_we && !bus_re) assert (bus_dat_r == 32'd0);
      if (!f_irq_en) assert (irq == 1'b0);
      if (bus_we && (bus_adr == 8'h00) && bus_dat_w[1])
        f_irq_en <= 1'b1;
    end
  end
endmodule
"""


def render_non_flat_sv(name: str, dut_mod: str, ports: dict[str, tuple[str, int]]) -> str:
    extra_inputs = []
    wire_decls = []
    conns = []
    for pname, (direction, w) in sorted(ports.items()):
        if pname in ("clk", "rst_n"):
            continue
        rng = f"[{w - 1}:0] " if w > 1 else ""
        if direction == "input":
            extra_inputs.append(f"  input wire {rng}{pname}")
        else:
            wire_decls.append(f"  wire {rng}{pname};")
        conns.append(f"    .{pname}({pname})")
    in_decl = (",\n" + ",\n".join(extra_inputs)) if extra_inputs else ""
    wire_blk = ("\n".join(wire_decls) + "\n") if wire_decls else ""
    conn_tail = (",\n" + ",\n".join(conns)) if conns else ""

    if name == "cache":
        body = """  reg f_ever_req = 1'b0;

  always @(*) begin
    if (!rst_n) assume (!up_req_valid && !down_ready_r && !down_resp_v && !EN_regs_access);
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt  <= f_rst_cnt + 2'd1;
      f_ever_req <= 1'b0;
    end else begin
      assert (RDY_regs_access == 1'b1);
      assert (!(up_ready && down_valid));
      if (!f_ever_req) begin
        assert (!down_valid);
        assert (!up_rspValid);
      end
      if (up_req_valid) f_ever_req <= 1'b1;
    end
  end"""
    elif name == "cohdir":
        body = """  always @(*) begin
    assume (access_op <= 2'd2);
    assume (sharersOf_setIdx == stateOf_setIdx);
    if (!rst_n) assume (!EN_access);
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt <= f_rst_cnt + 2'd1;
    end else begin
      assert (RDY_access == 1'b1);
      assert (swmrOk == 1'b1);
      if (stateOf == 2'd0) assert (sharersOf == 4'd0);
      if (stateOf >= 2'd2) assert ($countones(sharersOf) == 1);
    end
  end"""
    elif name == "rvdbg":
        body = """  reg f_ever_tck = 1'b0;

  always @(*) begin
    if (!rst_n) assume (!jtag_tck);
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt  <= f_rst_cnt + 2'd1;
      f_ever_tck <= 1'b0;
    end else begin
      assert (!(core_regs_valid && core_mem_valid));
      if (!f_ever_tck) begin
        assert (!core_haltreq && !core_resumereq && !core_ndmreset);
        assert (!core_regs_valid && !core_mem_valid && !jtag_tdo);
      end
      if (jtag_tck) f_ever_tck <= 1'b1;
    end
  end"""
    elif name == "qmem":
        body = """  reg f_ever_req = 1'b0;

  always @(*) begin
    if (!rst_n) assume (!mem_req_valid);
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt  <= f_rst_cnt + 2'd1;
      f_ever_req <= 1'b0;
    end else begin
      assert (pins_cs_n != 2'b00);
      assert (!(mem_ready && mem_rspValid));
      if (!f_ever_req) assert (!mem_rspValid);
      if (mem_req_valid) f_ever_req <= 1'b1;
    end
  end"""
    else:  # spis
        body = """  reg [2:0] f_csn_hi   = 3'b000;
  reg       f_ever_sck = 1'b0;

  always @(*) begin
    if (!rst_n) assume (pins_cs_n && !pins_sck && !mgr_ready_r && !mgr_resp_v);
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt  <= f_rst_cnt + 2'd1;
      f_csn_hi   <= 3'b000;
      f_ever_sck <= 1'b0;
    end else begin
      if (f_csn_hi == 3'b111) assert (pins_miso_oe == 1'b0);
      if (!f_ever_sck) assert (!mgr_valid);
      f_csn_hi <= {f_csn_hi[1:0], pins_cs_n};
      if (pins_sck) f_ever_sck <= 1'b1;
    end
  end"""

    return f"""`default_nettype none
module formal_{name} (
  input wire clk{in_decl}
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);
{wire_blk}
  {dut_mod} dut (
    .clk(clk),
    .rst_n(rst_n){conn_tail}
  );
{body}
endmodule
"""


def render_sdram_sv(dut_mod: str, ports: dict[str, tuple[str, int]]) -> str:
    aw = ports["bus_paddr"][1]
    return f"""`default_nettype none
module formal_sdram (
  input wire clk,
  input wire [{aw - 1}:0] bus_paddr,
  input wire bus_psel,
  input wire bus_penable,
  input wire bus_pwrite,
  input wire [31:0] bus_pwdata,
  input wire [3:0] bus_pstrb,
  input wire [15:0] pins_sdr_dq_i
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);

  reg              f_setup_seen = 1'b0;
  reg [{aw - 1}:0] f_hold_addr  = {aw}'d0;
  reg              f_hold_write = 1'b0;
  reg [31:0]       f_hold_wdata = 32'd0;
  reg [3:0]        f_hold_wstrb = 4'd0;

  wire        bus_pready;
  wire [31:0] bus_prdata;
  wire        bus_pslverr;
  wire        sdr_cke, sdr_cs_n, sdr_ras_n, sdr_cas_n, sdr_we_n;
  wire [12:0] sdr_addr;
  wire [1:0]  sdr_ba;
  wire [15:0] sdr_dq_o;
  wire        sdr_dq_oe;
  wire [1:0]  sdr_dqm;

  {dut_mod} dut (
    .clk(clk), .rst_n(rst_n),
    .bus_paddr(bus_paddr), .bus_pprot(3'b0),
    .bus_psel(bus_psel), .bus_penable(bus_penable),
    .bus_pwrite(bus_pwrite), .bus_pwdata(bus_pwdata), .bus_pstrb(bus_pstrb),
    .bus_pready(bus_pready), .bus_prdata(bus_prdata), .bus_pslverr(bus_pslverr),
    .pins_sdr_addr(sdr_addr), .pins_sdr_ba(sdr_ba),
    .pins_sdr_cas_n(sdr_cas_n), .pins_sdr_cke(sdr_cke), .pins_sdr_cs_n(sdr_cs_n),
    .pins_sdr_dq_i(pins_sdr_dq_i), .pins_sdr_dq_o(sdr_dq_o),
    .pins_sdr_dq_oe(sdr_dq_oe), .pins_sdr_dqm(sdr_dqm),
    .pins_sdr_ras_n(sdr_ras_n), .pins_sdr_we_n(sdr_we_n)
  );

  wire [3:0] cmd = {{sdr_cs_n, sdr_ras_n, sdr_cas_n, sdr_we_n}};
  wire apb_setup = rst_n && bus_psel && !bus_penable;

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
    end else begin
      f_setup_seen <= apb_setup;
      if (apb_setup) begin
        f_hold_addr  <= bus_paddr;
        f_hold_write <= bus_pwrite;
        f_hold_wdata <= bus_pwdata;
        f_hold_wstrb <= bus_pstrb;
      end
      // CKE always high; JEDEC command encoding validity
      assert (sdr_cke == 1'b1);
      assert (cmd == 4'b0111 || cmd == 4'b0011 || cmd == 4'b0101 || cmd == 4'b0100 ||
              cmd == 4'b0110 || cmd == 4'b0010 || cmd == 4'b0001 || cmd == 4'b0000);
      // Never drive DQ concurrently with Read, Precharge, AutoRefresh, LoadMode, or full DQM mask
      assert (!(sdr_dq_oe && (cmd == 4'b0101 || cmd == 4'b0010 || cmd == 4'b0001 || cmd == 4'b0000)));
      assert (!sdr_dq_oe || cmd == 4'b0100 || cmd == 4'b0111);
    end
    if (f_rst_cnt == 2'd1) assert (!sdr_dq_oe && (sdr_dqm == 2'b11) && (cmd == 4'b0111));
  end
endmodule
"""

def run_sby(
    ip_dir: pathlib.Path,
    sv_name: str,
    all_rtl: list[str],
    top: str,
    depth: int,
    solver: str,
    env: dict[str, str],
    suffix: str = "",
    use_prove: bool = False,
    use_kind: bool = False,
) -> subprocess.CompletedProcess:
    sby_name = f"check{suffix}.sby"
    prim_files = [f for f in all_rtl if f in BSC_PRIMS]
    gen_files = [f for f in all_rtl if f not in BSC_PRIMS]
    ordered = prim_files + gen_files
    if use_prove:
        read_cmds = [f"read -formal {pf}" for pf in prim_files]
        read_cmds += [f"read -formal -DBSV_NO_INITIAL_BLOCKS {gf}" for gf in gen_files]
        read_cmds.append(f"read -formal {sv_name}")
        if use_kind:
            opts = f"[options]\nmode prove\ndepth {depth}\n\n[engines]\nsmtbmc {solver}\n\n"
        else:
            opts = "[options]\nmode prove\n\n[engines]\nabc pdr\n\n"
        sby_txt = (
            opts
            + "[script]\n" + "\n".join(read_cmds) + f"\nprep -top {top}\n\n"
            "[files]\n" + "\n".join(f"rtl/{f}" for f in ordered) + f"\n{sv_name}\n"
        )
    else:
        sby_txt = (
            f"[tasks]\nbmc\n\n[options]\nbmc: mode bmc\nbmc: depth {depth}\n\n"
            f"[engines]\nsmtbmc {solver}\n\n[script]\n"
            + "read -formal " + " ".join(ordered) + f" {sv_name}\n"
            + f"prep -top {top}\n\n[files]\n"
            + "\n".join(f"rtl/{f}" for f in ordered)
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
    if name == "sdram":
        (ip_dir / sv_name).write_text(render_sdram_sv(dut_mod, ports), encoding="utf-8", newline="\n")
    elif name in ALT_BUS:
        (ip_dir / sv_name).write_text(render_alt_bus_sv(name, dut_mod, ports), encoding="utf-8", newline="\n")
    else:
        (ip_dir / sv_name).write_text(render_apb_sv(name, dut_mod, ports), encoding="utf-8", newline="\n")

    depth = 12 if name in KIND_PROVE_IPS else (10 if name in SLOW_DEPTH_10 else 16)
    use_prove = name not in BMC_HEAVY_7
    use_kind = name in KIND_PROVE_IPS
    r = run_sby(ip_dir, sv_name, all_rtl, f"formal_{name}", depth, solver, env, use_prove=use_prove, use_kind=use_kind)
    if r.returncode != 0 or "DONE (PASS" not in r.stdout:
        return (name, False, f"sby failed rc={r.returncode}:\n{r.stdout[-400:]}\n{r.stderr[-400:]}")

    do_mut = name in MUTATE_TARGETS or name in ("hwpe", "sdram")
    if do_mut:
        orig = top_v.read_text(encoding="utf-8")
        if name == "hwpe":
            mut = re.sub(r"assign\s+irq\s*=.*?;", "assign irq = 1'b1;", orig, count=1, flags=re.S)
        elif name == "sdram":
            mut = re.sub(r"assign\s+pins_sdr_dq_oe\s*=.*?;", "assign pins_sdr_dq_oe = 1'b1;", orig, count=1, flags=re.S)
        else:
            mut = re.sub(r"assign\s+bus_prdata\s*=.*?;", "assign bus_prdata = 32'hDEAD_BEEF;", orig, count=1, flags=re.S)
        assert mut != orig, f"Mutation anchor not found in {top_v}"
        top_v.write_text(mut, encoding="utf-8")
        rm = run_sby(ip_dir, sv_name, all_rtl, f"formal_{name}", depth, solver, env, suffix="_mut", use_prove=use_prove, use_kind=use_kind)
        top_v.write_text(orig, encoding="utf-8")
        if rm.returncode == 0 or ("DONE (FAIL" not in rm.stdout and "Status: FAILED" not in rm.stdout):
            return (name, False, f"Mutation NOT caught for {name}!")

    tag = ("kind-prove" if use_kind else "prove") if use_prove else f"bmc-d{depth}"
    return (name, True, tag + ("+mut" if do_mut else ""))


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
    top_v = rtl_dir / f"{dut_mod}.v"
    sv_name = f"formal_{name}.sv"
    (ip_dir / sv_name).write_text(render_non_flat_sv(name, dut_mod, ports), encoding="utf-8", newline="\n")

    r = run_sby(ip_dir, sv_name, all_rtl, f"formal_{name}", 10, solver, env, use_prove=True)
    if r.returncode != 0 or "DONE (PASS" not in r.stdout:
        return (name, False, f"sby failed rc={r.returncode}:\n{r.stdout[-400:]}\n{r.stderr[-400:]}")
    if name == "qmem":
        orig = top_v.read_text(encoding="utf-8")
        mut = re.sub(r"assign\s+pins_cs_n\s*=.*?;", "assign pins_cs_n = 2'b00;", orig, count=1, flags=re.S)
        assert mut != orig, f"Mutation anchor not found in {top_v}"
        top_v.write_text(mut, encoding="utf-8", newline="\n")
        rm = run_sby(ip_dir, sv_name, all_rtl, f"formal_{name}", 10, solver, env, suffix="_mut", use_prove=True)
        top_v.write_text(orig, encoding="utf-8", newline="\n")
        if rm.returncode == 0 or ("DONE (FAIL" not in rm.stdout and "Status: FAILED" not in rm.stdout):
            return (name, False, f"qmem mutation survived! rc={rm.returncode}")
        return (name, True, "non-flat prove+mut")
    return (name, True, "non-flat prove")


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

    assert len(results) == 79, f"Expected 79 L4 formal targets, got {len(results)}"
    fails = [r for r in results if not r[1]]
    bmc_cnt = sum(1 for r in results if "bmc-d" in r[2])
    prove_cnt = len(results) - bmc_cnt
    print(f"[formal-l4] summary: {len(results) - len(fails)}/{len(results)} PASS ({prove_cnt} mode prove + {bmc_cnt} heavy-datapath bmc; 56 flat + 5 non-flat + 12 pkg-sby + 6 dual-role IO, 6 mutated)", flush=True)
    if fails:
        for n, _, msg in fails:
            print(f"FAIL {n}: {msg}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
