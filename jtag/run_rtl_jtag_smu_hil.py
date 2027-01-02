#!/usr/bin/env python3
"""BP60: Pre-silicon live Verilator RTL JTAG TAP <-> ShouMu smu probe (rbb://) & Mklink-AI-Probe HIL gate."""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

# Allow running both with installed shoumu and from cloned repo
SHOUMU_ROOT = pathlib.Path(os.environ.get("SHOUMU_ROOT", str(pathlib.Path.home() / "xr" / "repos" / "shoumu")))
if (SHOUMU_ROOT / "src").is_dir():
    sys.path.insert(0, str(SHOUMU_ROOT / "src"))

from shoumu.deser import from_cmsis_svd
from shoumu.probe import RegField, SymbolicProbe, open_transport

# Complete synthesizable IEEE 1149.1 JTAG TAP (IRLEN=5, IDCODE=0x1DEAD001) + 41-bit RISC-V DMI + W1C MMIO peripheral
JTAG_MMIO_RTL = r"""
`timescale 1ns/1ps

module JtagDmiMmioTop (
    input  wire tck,
    input  wire tms,
    input  wire tdi,
    input  wire trst_n,
    output wire tdo,
    output wire [31:0] dbg_ctrl_q
);
    localparam [3:0]
        TLR    = 4'd0,  RTI    = 4'd1,  SEL_DR = 4'd2,  CAP_DR = 4'd3,
        SH_DR  = 4'd4,  EX1_DR = 4'd5,  PAU_DR = 4'd6,  EX2_DR = 4'd7,
        UPD_DR = 4'd8,  SEL_IR = 4'd9,  CAP_IR = 4'd10, SH_IR  = 4'd11,
        EX1_IR = 4'd12, PAU_IR = 4'd13, EX2_IR = 4'd14, UPD_IR = 4'd15;

    localparam [31:0] IDCODE_VAL = 32'h1DEA_D001;
    localparam [4:0]  IR_IDCODE  = 5'h01;
    localparam [4:0]  IR_DMI     = 5'h11;

    reg [3:0]  tap_st;
    reg [4:0]  ir_reg;
    reg [4:0]  ir_shift;
    reg [40:0] dr_shift;
    reg [40:0] dmi_rsp;
    reg [31:0] uart_ctrl_r;  // [0] en (rw), [4] irq_pend (w1c), [9:8] tx_mode (rw)
    reg [31:0] uart_stat_r;  // [0] tx_empty (ro)

    wire [6:0]  dmi_addr = dr_shift[40:34];
    wire [31:0] dmi_data = dr_shift[33:2];
    wire [1:0]  dmi_op   = dr_shift[1:0];

    // Safe hardware W1C register update on DMI address 0x10
    wire [31:0] ctrl_w1c_next =
        (dmi_data & 32'h0000_0301) |
        ((uart_ctrl_r & 32'h0000_0010) & ~(dmi_data & 32'h0000_0010));

    always @(posedge tck or negedge trst_n) begin
        if (!trst_n) begin
            tap_st      <= TLR;
            ir_reg      <= IR_IDCODE;
            ir_shift    <= 5'h01;
            dr_shift    <= {9'd0, IDCODE_VAL};
            dmi_rsp     <= 41'd0;
            uart_ctrl_r <= 32'h0000_0011; // en=1, irq_pend=1 (hardware-latched IRQ), tx_mode=0
            uart_stat_r <= 32'h0000_0001;
        end else begin
            case (tap_st)
                TLR:    tap_st <= tms ? TLR    : RTI;
                RTI:    tap_st <= tms ? SEL_DR : RTI;
                SEL_DR: tap_st <= tms ? SEL_IR : CAP_DR;
                CAP_DR: begin
                    tap_st <= tms ? EX1_DR : SH_DR;
                    if (ir_reg == IR_IDCODE)
                        dr_shift <= {9'd0, IDCODE_VAL};
                    else if (ir_reg == IR_DMI)
                        dr_shift <= dmi_rsp;
                    else
                        dr_shift <= 41'd0;
                end
                SH_DR: begin
                    tap_st <= tms ? EX1_DR : SH_DR;
                    if (ir_reg == IR_IDCODE)
                        dr_shift <= {9'd0, tdi, dr_shift[31:1]};
                    else
                        dr_shift <= {tdi, dr_shift[40:1]};
                end
                EX1_DR: tap_st <= tms ? UPD_DR : PAU_DR;
                PAU_DR: tap_st <= tms ? EX2_DR : PAU_DR;
                EX2_DR: tap_st <= tms ? UPD_DR : SH_DR;
                UPD_DR: begin
                    tap_st <= tms ? SEL_DR : RTI;
                    if (ir_reg == IR_DMI) begin
                        if (dmi_op == 2'd1) begin
                            if (dmi_addr == 7'h10)
                                dmi_rsp <= {dmi_addr, uart_ctrl_r, 2'd0};
                            else if (dmi_addr == 7'h11)
                                dmi_rsp <= {dmi_addr, uart_stat_r, 2'd0};
                            else
                                dmi_rsp <= {dmi_addr, 32'h0000_0000, 2'd0};
                        end else if (dmi_op == 2'd2) begin
                            if (dmi_addr == 7'h10) begin
                                uart_ctrl_r <= ctrl_w1c_next;
                                dmi_rsp <= {dmi_addr, ctrl_w1c_next, 2'd0};
                            end else begin
                                dmi_rsp <= {dmi_addr, 32'h0000_0000, 2'd0};
                            end
                        end
                    end
                end
                SEL_IR: tap_st <= tms ? TLR    : CAP_IR;
                CAP_IR: begin
                    tap_st   <= tms ? EX1_IR : SH_IR;
                    ir_shift <= 5'h01;
                end
                SH_IR: begin
                    tap_st   <= tms ? EX1_IR : SH_IR;
                    ir_shift <= {tdi, ir_shift[4:1]};
                end
                EX1_IR: tap_st <= tms ? UPD_IR : PAU_IR;
                PAU_IR: tap_st <= tms ? EX2_IR : PAU_IR;
                EX2_IR: tap_st <= tms ? UPD_IR : SH_IR;
                UPD_IR: begin
                    tap_st <= tms ? SEL_DR : RTI;
                    ir_reg <= ir_shift;
                end
            endcase
        end
    end

    assign tdo = (tap_st == SH_IR || tap_st == CAP_IR) ? ir_shift[0] : dr_shift[0];
    assign dbg_ctrl_q = uart_ctrl_r;
endmodule
"""

SIM_CPP = r"""
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include "VJtagDmiMmioTop.h"
#include "verilated.h"

int main(int argc, char **argv) {
    Verilated::commandArgs(argc, argv);
    std::string port_file;
    for (int i = 1; i + 1 < argc; ++i) {
        if (std::strcmp(argv[i], "--port-file") == 0) port_file = argv[i + 1];
    }
    int srv = ::socket(AF_INET, SOCK_STREAM, 0);
    int opt = 1;
    ::setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    addr.sin_port = 0;
    if (::bind(srv, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) != 0) return 2;
    if (::listen(srv, 4) != 0) return 3;
    socklen_t alen = sizeof(addr);
    ::getsockname(srv, reinterpret_cast<sockaddr*>(&addr), &alen);
    int port = ntohs(addr.sin_port);
    if (!port_file.empty()) {
        FILE *fp = std::fopen(port_file.c_str(), "w");
        if (fp) { std::fprintf(fp, "%d\n", port); std::fclose(fp); }
    }

    auto *dut = new VJtagDmiMmioTop();
    dut->trst_n = 1; dut->tck = 0; dut->tms = 1; dut->tdi = 0;
    dut->eval();
    dut->trst_n = 0;
    dut->eval();
    dut->trst_n = 1;
    dut->eval();

    for (int conn_idx = 0; conn_idx < 8; ++conn_idx) {
        int cli = ::accept(srv, nullptr, nullptr);
        if (cli < 0) break;
        char buf[1024];
        bool quit_all = false;
        while (true) {
            ssize_t n = ::recv(cli, buf, sizeof(buf), 0);
            if (n <= 0) break;
            for (ssize_t i = 0; i < n; ++i) {
                char ch = buf[i];
                if (ch == 'Q') { quit_all = false; goto close_cli; }
                if (ch == 'X') { quit_all = true; goto close_cli; }
                if (ch == 'R') {
                    char resp = dut->tdo ? '1' : '0';
                    (void)::send(cli, &resp, 1, 0);
                } else if (ch >= '0' && ch <= '7') {
                    int v = ch - '0';
                    dut->tck = (v >> 2) & 1;
                    dut->tms = (v >> 1) & 1;
                    dut->tdi = v & 1;
                    dut->eval();
                }
            }
        }
    close_cli:
        ::close(cli);
        if (quit_all) break;
    }
    ::close(srv);
    delete dut;
    return 0;
}
"""

SVD_XML = r"""<?xml version="1.0" encoding="utf-8"?>
<device schemaVersion="1.3">
  <name>OpenXiRang_HIL</name>
  <version>1.0</version>
  <peripherals>
    <peripheral>
      <name>uart0</name>
      <baseAddress>0x10000040</baseAddress>
      <registers>
        <register>
          <name>ctrl</name>
          <addressOffset>0x00</addressOffset>
          <size>32</size>
          <access>read-write</access>
          <resetValue>0x00000001</resetValue>
          <fields>
            <field><name>en</name><bitOffset>0</bitOffset><bitWidth>1</bitWidth><access>read-write</access></field>
            <field><name>irq_pend</name><bitOffset>4</bitOffset><bitWidth>1</bitWidth><access>read-write</access><modifiedWriteValues>oneToClear</modifiedWriteValues></field>
            <field><name>tx_mode</name><bitOffset>8</bitOffset><bitWidth>2</bitWidth><access>read-write</access></field>
          </fields>
        </register>
        <register>
          <name>status</name>
          <addressOffset>0x04</addressOffset>
          <size>32</size>
          <access>read-only</access>
          <resetValue>0x00000001</resetValue>
          <fields>
            <field><name>tx_empty</name><bitOffset>0</bitOffset><bitWidth>1</bitWidth><access>read-only</access></field>
          </fields>
        </register>
      </registers>
    </peripheral>
  </peripherals>
</device>
"""


def _wait_port(pf: pathlib.Path, timeout: float = 15.0) -> int:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pf.is_file():
            s = pf.read_text(encoding="utf-8").strip()
            if s.isdigit():
                return int(s)
        time.sleep(0.05)
    raise RuntimeError(f"Timed out waiting for Verilator RBB port file {pf}")


def _build_and_run_hil(rtl_src: str, work: pathlib.Path, *, expect_pass: bool) -> None:
    work.mkdir(parents=True, exist_ok=True)
    sv = work / "JtagDmiMmioTop.sv"
    cpp = work / "sim_main.cpp"
    obj = work / "obj"
    sv.write_text(rtl_src, encoding="utf-8", newline="\n")
    cpp.write_text(SIM_CPP, encoding="utf-8", newline="\n")

    vr = subprocess.run(
        ["verilator", "--cc", "--exe", "--build", "-j", "0", "-Wall",
         "--Mdir", str(obj), "-o", "sim_jtag_hil", "--top-module", "JtagDmiMmioTop",
         str(sv), str(cpp)],
        text=True, capture_output=True, timeout=120,
    )
    assert vr.returncode == 0, f"Verilator build failed:\n{vr.stdout}\n{vr.stderr}"

    pf = work / "rbb.port"
    sim_proc = subprocess.Popen([str(obj / "sim_jtag_hil"), "--port-file", str(pf)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        port = _wait_port(pf)
        # Build SymbolicProbe regmap directly from ShouMu CMSIS-SVD parser
        soc = from_cmsis_svd(SVD_XML)
        reg_map: dict[str, tuple[int, dict[str, RegField]]] = {}
        reg_json: dict[str, object] = {}
        for dev in soc.devices:
            for reg in dev.regs:
                key = f"{dev.name.lower()}.{reg.name.lower()}"
                addr = dev.base_addr + reg.offset
                fdict = {f.name.lower(): RegField(f.name.lower(), f.lo, f.width, "w1c" if f.woclr else f.access) for f in reg.fields}
                reg_map[key] = (addr, fdict)
                reg_json[key] = {
                    "addr": addr,
                    "fields": {fn: {"lsb": fv.lsb, "width": fv.width, "sw": fv.sw} for fn, fv in fdict.items()},
                }
        reg_file = work / "regmap.json"
        reg_file.write_text(json.dumps(reg_json), encoding="utf-8")

        uri = f"rbb://127.0.0.1:{port}"
        with open_transport(uri) as tr:
            idcode = tr.read_idcode()
            assert idcode == 0x1DEAD001, f"Unexpected IDCODE {idcode:#x}"
            pr = SymbolicProbe(tr, reg_map)
            init_val = pr.read_reg("uart0.ctrl")
            assert init_val == 0x00000011, f"Unexpected init ctrl={init_val:#x}"
            # Safe W1C RMW on live Verilator RTL: setting tx_mode=3 MUST preserve hardware irq_pend=1!
            pr.write_field("uart0.ctrl", "tx_mode", 3)
            after_rw = pr.read_reg("uart0.ctrl")
            if expect_pass:
                assert after_rw == 0x00000311, f"W1C irq_pend clobbered on live RTL! got={after_rw:#x}"
                # Explicit W1C clear
                pr.write_field("uart0.ctrl", "irq_pend", 1)
                after_clr = pr.read_reg("uart0.ctrl")
                assert after_clr == 0x00000301, f"W1C clear failed on live RTL! got={after_clr:#x}"
                diffs = pr.dump_diff_reset({"uart0.ctrl": 0x00000001, "uart0.status": 0x00000001})
                assert diffs == {"uart0.ctrl": (0x00000301, 0x00000001)}, diffs
            else:
                assert after_rw != 0x00000311, "RTL W1C mutant was NOT caught by live JTAG HIL probe!"
                return

        # Also exercise real `smu probe` CLI subprocess against live Verilator RTL over rbb://
        env = dict(os.environ)
        env["PYTHONPATH"] = f"{SHOUMU_ROOT / 'src'}:{env.get('PYTHONPATH', '')}"
        r_id = subprocess.run(
            [sys.executable, "-m", "shoumu.cli", "probe", "idcode", "--transport", uri],
            env=env, text=True, capture_output=True, check=True, timeout=30,
        )
        assert "0x1dead001" in r_id.stdout.lower(), r_id.stdout
        r_rd = subprocess.run(
            [sys.executable, "-m", "shoumu.cli", "probe", "read", "uart0.ctrl", "--regmap", str(reg_file), "--transport", uri],
            env=env, text=True, capture_output=True, check=True, timeout=30,
        )
        assert "0x00000301" in r_rd.stdout.lower(), r_rd.stdout
    finally:
        sim_proc.terminate()
        try:
            sim_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            sim_proc.kill()


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="oxr_jtag_hil_") as td:
        base = pathlib.Path(td)
        _build_and_run_hil(JTAG_MMIO_RTL, base / "gold", expect_pass=True)
        print("[jtag_hil] golden Verilator RTL JTAG TAP <-> smu probe rbb:// PASS (IDCODE=0x1dead001, W1C preserved)", flush=True)

        # Real RTL mutant: W1C gate replaced by naive overwrite (writing 0 to bit 4 clobbers irq_pend)
        old_line = "((uart_ctrl_r & 32'h0000_0010) & ~(dmi_data & 32'h0000_0010));"
        new_line = "(dmi_data & 32'h0000_0010);"
        assert old_line in JTAG_MMIO_RTL
        _build_and_run_hil(JTAG_MMIO_RTL.replace(old_line, new_line, 1), base / "mut", expect_pass=False)
        print("[jtag_hil] mutant=rtl_w1c_naive_overwrite KILLED over live JTAG bitbang", flush=True)

    print("[jtag_hil] LIVE_RTL_JTAG_SMU_PROBE_HIL_PASS (mutants_killed=1/1)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
