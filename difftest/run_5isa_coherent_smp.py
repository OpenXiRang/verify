#!/usr/bin/env python3
"""5-ISA Coherent Heterogeneous SMP Verification (BP26):
Compiles and simulates ALL 5 real OpenXiRang coherent 64-bit RTL processor tiles simultaneously:
  - Tile 0: rvcore  (RV64IMAZicsr BSV mkRvCohTile64)
  - Tile 1: aacore  (AArch64 ARMv8.1-A Chisel AaCoreTile)
  - Tile 2: lacore  (LoongArch64 Chisel LaCoreTile)
  - Tile 3: mpcore  (MIPS64r6 Chisel MpCoreTile)
  - Tile 4: xxcore  (x86-64 Chisel XxCoreTile)
connected over the REAL BSV MESI coherence directory L2 hub (ipcoh/cohdir mkCohL2Hub).

All 5 tiles concurrently execute native compiler-generated machine code over shared coherent lines:
  1. 5-hop dirty ownership token ring (RV64 -> AArch64 -> LoongArch64 -> MIPS64r6 -> x86-64 -> RV64)
     forcing cross-ISA CohProbe invalidations and dirty CohRel writebacks through mkCohL2Hub.
  2. Cross-ISA coherent atomic accumulation (AMOADD.D, LDADD, AMADD_DB.D, LLD/SCD, LOCK XADD).
  3. Per-cycle directory SWMR invariant (hub.swmrOk == 1) and zero snoop timeout verification.
  4. Real snoop-invalidation mutation kill (suppressing CohProbe writeback -> stale data -> KILLED).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPOS = Path.home() / "xr" / "repos"

SH_BASE = 0x80030000
INIT_DATA = 0x1000000000000001
INIT_ATOM = 0x100

RV_START = r"""
.section .text.init
.globl _start
_start:
    li sp, 0x8001E000
    call kmain
1:  ebreak
    j 1b
"""

RV_C = r"""
#include <stdint.h>
#define LINE_TURN ((volatile uint64_t *)0x80030000ULL)
#define LINE_DATA ((volatile uint64_t *)0x80030008ULL)
#define LINE_ATOM ((volatile uint64_t *)0x80030010ULL)
#define LINE_DONE ((volatile uint64_t *)0x80030018ULL)
#define LINE_ELEV ((volatile uint64_t *)0x80030020ULL)
#define ELEV_CTRL ((volatile uint64_t *)0x09010000ULL)
void kmain(void) {
    uint64_t d = *LINE_DATA;
    *LINE_DATA = (d ^ 0x1111ULL) + 0x101ULL;
    uint64_t addv = 0x1000ULL, oldv = 0;
    __asm__ volatile("amoadd.d %0, %2, (%1)" : "=r"(oldv) : "r"(LINE_ATOM), "r"(addv) : "memory");
    *ELEV_CTRL = 0xCULL;
    while (((*ELEV_CTRL) & 0x3ULL) != 0x3ULL) {}
    *LINE_ELEV = (*LINE_ELEV) | (1ULL << 0);
    *LINE_TURN = 1ULL;
    while (*LINE_TURN != 5ULL) {}
    uint64_t fd = *LINE_DATA;
    uint64_t fa = *LINE_ATOM;
    *LINE_DONE = fd ^ fa;
}
"""

AA_START = r"""
.section .text.init
.globl _start
_start:
    ldr x0, =0x8001F000
    mov sp, x0
    bl kmain
1:  hlt #0
    b 1b
"""

AA_C = r"""
#include <stdint.h>
#define LINE_TURN ((volatile uint64_t *)0x80030000ULL)
#define LINE_DATA ((volatile uint64_t *)0x80030008ULL)
#define LINE_ATOM ((volatile uint64_t *)0x80030010ULL)
#define LINE_ELEV ((volatile uint64_t *)0x80030020ULL)
#define ELEV_CTRL ((volatile uint64_t *)0x09010000ULL)
void kmain(void) {
    while (*LINE_TURN != 1ULL) {}
    uint64_t d = *LINE_DATA;
    *LINE_DATA = (d ^ 0x2222ULL) + 0x202ULL;
    uint64_t addv = 0x2000ULL, oldv = 0;
    __asm__ volatile("ldadd %2, %0, [%1]" : "=&r"(oldv) : "r"(LINE_ATOM), "r"(addv) : "memory");
    *ELEV_CTRL = 0xCULL;
    while (((*ELEV_CTRL) & 0x3ULL) != 0x3ULL) {}
    *LINE_ELEV = (*LINE_ELEV) | (1ULL << 1);
    *LINE_TURN = 2ULL;
}
"""

LA_START = r"""
.section .text.init
.globl _start
_start:
    li.d $sp, 0x80020000
    bl kmain
1:  break 0
    b 1b
"""

LA_C = r"""
#include <stdint.h>
#define LINE_TURN ((volatile uint64_t *)0x80030000ULL)
#define LINE_DATA ((volatile uint64_t *)0x80030008ULL)
#define LINE_ATOM ((volatile uint64_t *)0x80030010ULL)
#define LINE_ELEV ((volatile uint64_t *)0x80030020ULL)
#define ELEV_CTRL ((volatile uint64_t *)0x09010000ULL)
void kmain(void) {
    while (*LINE_TURN != 2ULL) {}
    uint64_t d = *LINE_DATA;
    *LINE_DATA = (d ^ 0x3333ULL) + 0x303ULL;
    uint64_t addv = 0x3000ULL, oldv = 0;
    __asm__ volatile("amadd_db.d %0, %2, %1" : "=&r"(oldv) : "r"(LINE_ATOM), "r"(addv) : "memory");
    *ELEV_CTRL = 0xCULL;
    while (((*ELEV_CTRL) & 0x3ULL) != 0x3ULL) {}
    *LINE_ELEV = (*LINE_ELEV) | (1ULL << 2);
    *LINE_TURN = 3ULL;
}
"""

MP_START = r"""
.section .text.init
.set noreorder
.globl _start
_start:
    ori    $sp, $zero, 0x8002
    dsll   $sp, $sp, 16
    ori    $sp, $sp, 0x1000
    balc   kmain
1:  break 0
    bc 1b
"""

MP_C = r"""
#include <stdint.h>
static inline volatile uint64_t *sh_ptr(uint64_t off) {
    uint64_t base = 0x8003ULL;
    return (volatile uint64_t *)((base << 16) + off);
}
void kmain(void) {
    volatile uint64_t *turn = sh_ptr(0x00);
    volatile uint64_t *data = sh_ptr(0x08);
    volatile uint64_t *atom = sh_ptr(0x10);
    volatile uint64_t *elev_line = sh_ptr(0x20);
    uint64_t eb = 0x0901ULL;
    volatile uint64_t *elev = (volatile uint64_t *)(eb << 16);
    while (*turn != 3ULL) {}
    uint64_t d = *data;
    *data = (d ^ 0x4444ULL) + 0x404ULL;
    uint64_t oldv = 0, tmp = 0, addv = 0x4000ULL;
    __asm__ volatile(
        "1: lld %0, 0(%2)\n"
        "   daddu %1, %0, %3\n"
        "   scd %1, 0(%2)\n"
        "   beqzc %1, 1b\n"
        : "=&r"(oldv), "=&r"(tmp) : "r"(atom), "r"(addv) : "memory"
    );
    *elev = 0xCULL;
    while (((*elev) & 0x3ULL) != 0x3ULL) {}
    *elev_line = (*elev_line) | (1ULL << 3);
    *turn = 4ULL;
}
"""

XX_START = r"""
.section .text.init
.code64
.globl _start
_start:
    movabs $0x80022000, %rsp
    call kmain
1:  hlt
    jmp 1b
"""

XX_C = r"""
#include <stdint.h>
static inline volatile uint64_t *sh_ptr(uint64_t off) {
    uint64_t base = 0x80030000ULL;
    return (volatile uint64_t *)(base + off);
}
void kmain(void) {
    volatile uint64_t *turn = sh_ptr(0x00);
    volatile uint64_t *data = sh_ptr(0x08);
    volatile uint64_t *atom = sh_ptr(0x10);
    volatile uint64_t *elev_line = sh_ptr(0x20);
    volatile uint64_t *elev = (volatile uint64_t *)0x09010000ULL;
    while (*turn != 4ULL) {}
    uint64_t d = *data;
    *data = (d ^ 0x5555ULL) + 0x505ULL;
    uint64_t oldv = 0x5000ULL;
    __asm__ volatile("lock xaddq %0, (%1)" : "+r"(oldv) : "r"(atom) : "memory", "cc");
    *elev = 0xCULL;
    while (((*elev) & 0x3ULL) != 0x3ULL) {}
    *elev_line = (*elev_line) | (1ULL << 4);
    *turn = 5ULL;
}
"""

HUB_BSV = r"""
package Hetero5Hub;
import CohIf::*;
import CohL2Hub::*;
(* synthesize *)
module mkHetero5CohHub(CohL2HubIfc#(8, 16));
  let m <- mkCohL2Hub(64);
  return m;
endmodule
endpackage
"""

TOP_SV = r"""
/* verilator lint_off DECLFILENAME */
/* verilator lint_off UNUSEDSIGNAL */
/* verilator lint_off PINCONNECTEMPTY */
module Hetero5SmpTop (
  input  logic        clk,
  input  logic        rst,
  input  logic        run_en,
  // Tile 0..4 CohBus -> C++ NoC / directory bridge
  output logic [4:0]  t_acq_valid,
  output logic [63:0] t_acq_addr_0, t_acq_addr_1, t_acq_addr_2, t_acq_addr_3, t_acq_addr_4,
  output logic [1:0]  t_acq_perm_0, t_acq_perm_1, t_acq_perm_2, t_acq_perm_3, t_acq_perm_4,
  input  logic [4:0]  t_acq_ready,
  input  logic [4:0]  t_probe_valid,
  input  logic [63:0] t_probe_addr_0, t_probe_addr_1, t_probe_addr_2, t_probe_addr_3, t_probe_addr_4,
  input  logic [1:0]  t_probe_cap_0, t_probe_cap_1, t_probe_cap_2, t_probe_cap_3, t_probe_cap_4,
  output logic [4:0]  t_probe_ready,
  output logic [4:0]  t_rel_valid,
  output logic [63:0] t_rel_addr_0, t_rel_addr_1, t_rel_addr_2, t_rel_addr_3, t_rel_addr_4,
  output logic [4:0]  t_rel_hasdata,
  output logic [63:0] t_rel_data_0, t_rel_data_1, t_rel_data_2, t_rel_data_3, t_rel_data_4,
  input  logic [4:0]  t_rel_ready,
  input  logic [4:0]  t_grant_valid,
  input  logic [1:0]  t_grant_perm_0, t_grant_perm_1, t_grant_perm_2, t_grant_perm_3, t_grant_perm_4,
  input  logic [63:0] t_grant_data_0, t_grant_data_1, t_grant_data_2, t_grant_data_3, t_grant_data_4,
  output logic [4:0]  t_halted,
  output logic [63:0] t_commits_0, t_commits_1, t_commits_2, t_commits_3, t_commits_4,
  // Real BSV MESI Directory L2 Hub (mkHetero5CohHub)
  input  logic        hub_en_submit,
  input  logic [2:0]  hub_sub_mid,
  input  logic [3:0]  hub_sub_set,
  input  logic        hub_sub_excl,
  output logic        hub_rdy_submit,
  output logic        hub_probe_valid,
  output logic [7:0]  hub_probe_mask,
  output logic [3:0]  hub_probe_set,
  input  logic        hub_en_pack,
  input  logic [2:0]  hub_pack_mid,
  input  logic        hub_pack_hasdata,
  input  logic [63:0] hub_pack_data,
  output logic        hub_grant_valid,
  output logic [2:0]  hub_grant_master,
  output logic [63:0] hub_grant_data,
  input  logic        hub_en_gack,
  input  logic        hub_en_seed,
  input  logic [3:0]  hub_seed_set,
  input  logic [63:0] hub_seed_val,
  input  logic [3:0]  hub_peek_set,
  output logic [63:0] hub_peek_val,
  output logic        hub_swmr_ok,
  output logic        hub_snoop_timeout
);
  logic rst_n;
  assign rst_n = ~rst;

  // Tile 0: RV64 BSV mkRvCohTile64
  logic [72:0] rv_acq;
  logic [136:0] rv_rel;
  assign t_acq_addr_0  = rv_acq[72:9];
  assign t_acq_perm_0  = rv_acq[6:5];
  assign t_rel_addr_0  = rv_rel[136:73];
  assign t_rel_data_0  = rv_rel[68:5];
  assign t_rel_hasdata[0] = rv_rel[4];

  mkRvCohTile64 u_rv (
    .CLK(clk),
    .RST_N(rst_n),
    .socket_mmio_valid(),
    .socket_mmio_req(),
    .socket_mmio_ready_r(1'b1),
    .socket_mmio_resp_v(1'b0),
    .socket_mmio_resp_x(65'd0),
    .socket_coh_acqValid(t_acq_valid[0]),
    .socket_coh_acq(rv_acq),
    .socket_coh_acqReady_r(t_acq_ready[0]),
    .socket_coh_probe_v(t_probe_valid[0]),
    .socket_coh_probe_p({t_probe_addr_0, t_probe_cap_0, 4'd0}),
    .socket_coh_probeReady(t_probe_ready[0]),
    .socket_coh_relValid(t_rel_valid[0]),
    .socket_coh_rel(rv_rel),
    .socket_coh_relReady_r(t_rel_ready[0]),
    .socket_coh_grant_v(t_grant_valid[0]),
    .socket_coh_grant_g({t_grant_perm_0, t_grant_data_0, 1'b1, 4'd0, 1'b0}),
    .socket_coh_grantAckValid(),
    .socket_coh_grantAck(),
    .socket_dbg_req_valid(1'b0),
    .socket_dbg_req_r(85'd0),
    .socket_dbg_ready(),
    .socket_dbg_rspValid(),
    .socket_dbg_rsp(),
    .socket_custom_0_cmdValid(), .socket_custom_0_cmd(), .socket_custom_0_cmdReady_r(1'b1),
    .socket_custom_0_resp_v(1'b0), .socket_custom_0_resp_r(70'd0), .socket_custom_0_busy_b(1'b0), .socket_custom_0_interrupt_irq(1'b0),
    .socket_custom_1_cmdValid(), .socket_custom_1_cmd(), .socket_custom_1_cmdReady_r(1'b1),
    .socket_custom_1_resp_v(1'b0), .socket_custom_1_resp_r(70'd0), .socket_custom_1_busy_b(1'b0), .socket_custom_1_interrupt_irq(1'b0),
    .socket_custom_2_cmdValid(), .socket_custom_2_cmd(), .socket_custom_2_cmdReady_r(1'b1),
    .socket_custom_2_resp_v(1'b0), .socket_custom_2_resp_r(70'd0), .socket_custom_2_busy_b(1'b0), .socket_custom_2_interrupt_irq(1'b0),
    .socket_extIrq_irq(1'b0),
    .tileActive(),
    .halted(t_halted[0]),
    .pcOut(),
    .commitCount(t_commits_0),
    .commitValid(), .commitPc(), .commitRd(), .commitWdata(),
    .trapValid(), .trapCause(), .stvalOut()
  );

  // Tile 1: AArch64 Chisel AaCoreTile
  AaCoreTile u_aa (
    .clock(clk), .reset(rst),
    .io_resetVec(64'h0000000080002000), .io_runEn(run_en),
    .io_socket_mmio_ready(1'b1), .io_socket_mmio_rspValid(1'b0), .io_socket_mmio_rdata(64'd0),
    .io_socket_coh_acqValid(t_acq_valid[1]), .io_socket_coh_acqAddr(t_acq_addr_1), .io_socket_coh_acqToPerm(t_acq_perm_1),
    .io_socket_coh_acqReady(t_acq_ready[1]),
    .io_socket_coh_probeValid(t_probe_valid[1]), .io_socket_coh_probeAddr(t_probe_addr_1), .io_socket_coh_probeCapPerm(t_probe_cap_1),
    .io_socket_coh_probeReady(t_probe_ready[1]),
    .io_socket_coh_relValid(t_rel_valid[1]), .io_socket_coh_relAddr(t_rel_addr_1), .io_socket_coh_relToPerm(),
    .io_socket_coh_relHasData(t_rel_hasdata[1]), .io_socket_coh_relData(t_rel_data_1), .io_socket_coh_relReady(t_rel_ready[1]),
    .io_socket_coh_grantValid(t_grant_valid[1]), .io_socket_coh_grantToPerm(t_grant_perm_1), .io_socket_coh_grantData(t_grant_data_1),
    .io_socket_coh_grantAckValid(),
    .io_socket_extIrq(1'b0),
    .io_halted(t_halted[1]), .io_pcOut(), .io_commitCount(t_commits_1),
    .io_dualCount(), .io_trapCount(), .io_ptwWalks(), .io_x0Out()
  );

  // Tile 2: LoongArch64 Chisel LaCoreTile
  LaCoreTile u_la (
    .clock(clk), .reset(rst),
    .io_resetVec(64'h0000000080004000), .io_runEn(run_en),
    .io_socket_mmio_ready(1'b1), .io_socket_mmio_rspValid(1'b0), .io_socket_mmio_rdata(64'd0),
    .io_socket_coh_acqValid(t_acq_valid[2]), .io_socket_coh_acqAddr(t_acq_addr_2), .io_socket_coh_acqToPerm(t_acq_perm_2),
    .io_socket_coh_acqReady(t_acq_ready[2]),
    .io_socket_coh_probeValid(t_probe_valid[2]), .io_socket_coh_probeAddr(t_probe_addr_2), .io_socket_coh_probeCapPerm(t_probe_cap_2),
    .io_socket_coh_probeReady(t_probe_ready[2]),
    .io_socket_coh_relValid(t_rel_valid[2]), .io_socket_coh_relAddr(t_rel_addr_2), .io_socket_coh_relToPerm(),
    .io_socket_coh_relHasData(t_rel_hasdata[2]), .io_socket_coh_relData(t_rel_data_2), .io_socket_coh_relReady(t_rel_ready[2]),
    .io_socket_coh_grantValid(t_grant_valid[2]), .io_socket_coh_grantToPerm(t_grant_perm_2), .io_socket_coh_grantData(t_grant_data_2),
    .io_socket_coh_grantAckValid(),
    .io_socket_extIrq(1'b0),
    .io_halted(t_halted[2]), .io_pcOut(), .io_commitCount(t_commits_2),
    .io_dualCount(), .io_trapCount(), .io_ptwWalks(), .io_r4Out()
  );

  // Tile 3: MIPS64r6 Chisel MpCoreTile
  MpCoreTile u_mp (
    .clock(clk), .reset(rst),
    .io_resetVec(64'h0000000080006000), .io_runEn(run_en),
    .io_socket_mmio_ready(1'b1), .io_socket_mmio_rspValid(1'b0), .io_socket_mmio_rdata(64'd0),
    .io_socket_coh_acqValid(t_acq_valid[3]), .io_socket_coh_acqAddr(t_acq_addr_3), .io_socket_coh_acqToPerm(t_acq_perm_3),
    .io_socket_coh_acqReady(t_acq_ready[3]),
    .io_socket_coh_probeValid(t_probe_valid[3]), .io_socket_coh_probeAddr(t_probe_addr_3), .io_socket_coh_probeCapPerm(t_probe_cap_3),
    .io_socket_coh_probeReady(t_probe_ready[3]),
    .io_socket_coh_relValid(t_rel_valid[3]), .io_socket_coh_relAddr(t_rel_addr_3), .io_socket_coh_relToPerm(),
    .io_socket_coh_relHasData(t_rel_hasdata[3]), .io_socket_coh_relData(t_rel_data_3), .io_socket_coh_relReady(t_rel_ready[3]),
    .io_socket_coh_grantValid(t_grant_valid[3]), .io_socket_coh_grantToPerm(t_grant_perm_3), .io_socket_coh_grantData(t_grant_data_3),
    .io_socket_coh_grantAckValid(),
    .io_socket_extIrq(1'b0),
    .io_halted(t_halted[3]), .io_pcOut(), .io_commitCount(t_commits_3),
    .io_dualCount(), .io_trapCount(), .io_ptwWalks(), .io_v0Out()
  );

  // Tile 4: x86-64 Chisel XxCoreTile
  XxCoreTile u_xx (
    .clock(clk), .reset(rst),
    .io_resetVec(64'h0000000080008000), .io_runEn(run_en),
    .io_socket_mmio_ready(1'b1), .io_socket_mmio_rspValid(1'b0), .io_socket_mmio_rdata(64'd0),
    .io_socket_coh_acqValid(t_acq_valid[4]), .io_socket_coh_acqAddr(t_acq_addr_4), .io_socket_coh_acqToPerm(t_acq_perm_4),
    .io_socket_coh_acqReady(t_acq_ready[4]),
    .io_socket_coh_probeValid(t_probe_valid[4]), .io_socket_coh_probeAddr(t_probe_addr_4), .io_socket_coh_probeCapPerm(t_probe_cap_4),
    .io_socket_coh_probeReady(t_probe_ready[4]),
    .io_socket_coh_relValid(t_rel_valid[4]), .io_socket_coh_relAddr(t_rel_addr_4), .io_socket_coh_relToPerm(),
    .io_socket_coh_relHasData(t_rel_hasdata[4]), .io_socket_coh_relData(t_rel_data_4), .io_socket_coh_relReady(t_rel_ready[4]),
    .io_socket_coh_grantValid(t_grant_valid[4]), .io_socket_coh_grantToPerm(t_grant_perm_4), .io_socket_coh_grantData(t_grant_data_4),
    .io_socket_coh_grantAckValid(),
    .io_socket_extIrq(1'b0),
    .io_halted(t_halted[4]), .io_pcOut(), .io_commitCount(t_commits_4),
    .io_dualCount(), .io_trapCount(), .io_ptwWalks(), .io_raxOut()
  );

  // Real BSV MESI Directory L2 Hub (8 sharers, 16 coherent lines)
  mkHetero5CohHub u_hub (
    .CLK(clk), .RST_N(rst_n),
    .submitReq_mid(hub_sub_mid),
    .submitReq_setIdx(hub_sub_set),
    .submitReq_exclusive(hub_sub_excl),
    .submitReq_amo(4'd0),
    .submitReq_cmo(3'd0),
    .submitReq_operand(64'd0),
    .submitReq_cmpVal(64'd0),
    .submitReq_qosId(4'd0),
    .submitReq_acqRel(1'b0),
    .EN_submitReq(hub_en_submit),
    .submitReq(),
    .RDY_submitReq(hub_rdy_submit),
    .probeValid(hub_probe_valid),
    .probeMask(hub_probe_mask),
    .probeSet(hub_probe_set),
    .probeAck_mid(hub_pack_mid),
    .probeAck_hasData(hub_pack_hasdata),
    .probeAck_dirtyData(hub_pack_data),
    .EN_probeAck(hub_en_pack),
    .RDY_probeAck(),
    .grantValid(hub_grant_valid),
    .grantMaster(hub_grant_master),
    .grantData(hub_grant_data),
    .grantScOk(),
    .grantErr(),
    .EN_grantAck(hub_en_gack),
    .RDY_grantAck(),
    .icacheInvalPulse(),
    .swmrOk(hub_swmr_ok),
    .eccUncorrectable(),
    .eccCorrectedCount(),
    .snoopTimeout(hub_snoop_timeout),
    .peekLine_setIdx(hub_peek_set),
    .peekLine(hub_peek_val),
    .injectEccFlip_setIdx(4'd0),
    .injectEccFlip_flipMask(72'd0),
    .EN_injectEccFlip(1'b0),
    .RDY_injectEccFlip(),
    .seedLine_setIdx(hub_seed_set),
    .seedLine_val(hub_seed_val),
    .EN_seedLine(hub_en_seed),
    .RDY_seedLine()
  );
endmodule
/* verilator lint_on PINCONNECTEMPTY */
/* verilator lint_on UNUSEDSIGNAL */
/* verilator lint_on DECLFILENAME */
"""

CPP_TB = r"""
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <vector>
#include "VHetero5SmpTop.h"
#include "verilated.h"

static constexpr uint64_t RAM_BASE = 0x80000000ULL;
static constexpr size_t   RAM_SZ   = 0x40000; // 256 KB
static constexpr uint64_t SH_BASE  = 0x80030000ULL;
static constexpr uint64_t SH_END   = 0x80030080ULL; // 16 lines x 8B

static void load_bin(std::vector<uint8_t>& ram, const char* path, uint64_t addr) {
    std::ifstream f(path, std::ios::binary);
    if (!f) { std::fprintf(stderr, "Missing bin %s\n", path); std::exit(2); }
    f.seekg(0, std::ios::end);
    size_t sz = (size_t)f.tellg();
    f.seekg(0, std::ios::beg);
    f.read(reinterpret_cast<char*>(&ram[addr - RAM_BASE]), sz);
}

int main(int argc, char** argv) {
    if (argc < 6) return 2;
    bool mutate_drop_probe = (argc >= 7 && std::strcmp(argv[6], "--mutate-drop-probe") == 0);

    std::vector<uint8_t> ram(RAM_SZ, 0);
    load_bin(ram, argv[1], 0x80000000ULL); // RV64
    load_bin(ram, argv[2], 0x80002000ULL); // AArch64
    load_bin(ram, argv[3], 0x80004000ULL); // LoongArch64
    load_bin(ram, argv[4], 0x80006000ULL); // MIPS64r6
    load_bin(ram, argv[5], 0x80008000ULL); // x86-64

    auto r64 = [&](uint64_t pa) -> uint64_t {
        if (pa < RAM_BASE || pa + 8 > RAM_BASE + RAM_SZ) return 0;
        uint64_t v = 0; std::memcpy(&v, &ram[pa - RAM_BASE], 8); return v;
    };
    auto w64 = [&](uint64_t pa, uint64_t v) {
        if (pa < RAM_BASE || pa + 8 > RAM_BASE + RAM_SZ) return;
        std::memcpy(&ram[pa - RAM_BASE], &v, 8);
    };

    const uint64_t init_data = 0x1000000000000001ULL;
    const uint64_t init_atom = 0x100ULL;
    w64(SH_BASE + 0x00, 0ULL);
    w64(SH_BASE + 0x08, init_data);
    w64(SH_BASE + 0x10, init_atom);
    w64(SH_BASE + 0x18, 0ULL);
    w64(SH_BASE + 0x20, 0ULL);

    VHetero5SmpTop dut;
    dut.clk = 0; dut.rst = 1; dut.run_en = 0;
    dut.t_acq_ready = 0;
    dut.t_probe_valid = 0;
    dut.t_rel_ready = 0x1F;
    dut.t_grant_valid = 0;
    dut.hub_en_submit = 0; dut.hub_en_pack = 0; dut.hub_en_gack = 0; dut.hub_en_seed = 0;
    dut.hub_peek_set = 0;
    for (int i = 0; i < 6; ++i) { dut.clk = 0; dut.eval(); dut.clk = 1; dut.eval(); }
    dut.rst = 0;

    // Seed real BSV mkHetero5CohHub lines 0..3 with initial coherent state
    uint64_t seed_vals[5] = {0ULL, init_data, init_atom, 0ULL, 0ULL};
    for (int s = 0; s < 5; ++s) {
        dut.hub_en_seed = 1; dut.hub_seed_set = s; dut.hub_seed_val = seed_vals[s];
        dut.clk = 0; dut.eval(); dut.clk = 1; dut.eval();
    }
    dut.hub_en_seed = 0;
    dut.run_en = 1;

    auto get_acq_addr = [&](int i) -> uint64_t {
        switch (i) { case 0: return dut.t_acq_addr_0; case 1: return dut.t_acq_addr_1; case 2: return dut.t_acq_addr_2; case 3: return dut.t_acq_addr_3; default: return dut.t_acq_addr_4; }
    };
    auto get_acq_perm = [&](int i) -> uint8_t {
        switch (i) { case 0: return dut.t_acq_perm_0; case 1: return dut.t_acq_perm_1; case 2: return dut.t_acq_perm_2; case 3: return dut.t_acq_perm_3; default: return dut.t_acq_perm_4; }
    };
    auto get_rel_addr = [&](int i) -> uint64_t {
        switch (i) { case 0: return dut.t_rel_addr_0; case 1: return dut.t_rel_addr_1; case 2: return dut.t_rel_addr_2; case 3: return dut.t_rel_addr_3; default: return dut.t_rel_addr_4; }
    };
    auto get_rel_data = [&](int i) -> uint64_t {
        switch (i) { case 0: return dut.t_rel_data_0; case 1: return dut.t_rel_data_1; case 2: return dut.t_rel_data_2; case 3: return dut.t_rel_data_3; default: return dut.t_rel_data_4; }
    };
    auto set_probe = [&](int i, uint64_t addr, uint8_t cap) {
        switch (i) {
            case 0: dut.t_probe_addr_0 = addr; dut.t_probe_cap_0 = cap; break;
            case 1: dut.t_probe_addr_1 = addr; dut.t_probe_cap_1 = cap; break;
            case 2: dut.t_probe_addr_2 = addr; dut.t_probe_cap_2 = cap; break;
            case 3: dut.t_probe_addr_3 = addr; dut.t_probe_cap_3 = cap; break;
            default: dut.t_probe_addr_4 = addr; dut.t_probe_cap_4 = cap; break;
        }
    };
    auto set_grant = [&](int i, uint8_t perm, uint64_t data) {
        switch (i) {
            case 0: dut.t_grant_perm_0 = perm; dut.t_grant_data_0 = data; break;
            case 1: dut.t_grant_perm_1 = perm; dut.t_grant_data_1 = data; break;
            case 2: dut.t_grant_perm_2 = perm; dut.t_grant_data_2 = data; break;
            case 3: dut.t_grant_perm_3 = perm; dut.t_grant_data_3 = data; break;
            default: dut.t_grant_perm_4 = perm; dut.t_grant_data_4 = data; break;
        }
    };

    bool priv_g_pend[5] = {false}; uint64_t priv_g_addr[5] = {0}; uint8_t priv_g_perm[5] = {1};
    int  excl_hold[16] = {0};
    bool hub_busy = false;
    int  hub_owner = 0;
    bool hub_excl = false;
    uint64_t hub_pa = 0;
    uint8_t probe_sent_mask = 0;
    uint8_t probe_acked_mask = 0;
    int rr = 0;

    uint64_t swmr_violations = 0, snoop_probes = 0, dirty_wbs = 0, hub_grants = 0;

    for (int cyc = 0; cyc < 160000; ++cyc) {
        // Clear single-cycle hub control pulses
        dut.hub_en_submit = 0; dut.hub_en_pack = 0; dut.hub_en_gack = 0; dut.hub_en_seed = 0;
        dut.t_probe_valid = 0;
        dut.t_grant_valid = 0;

        // Deliver pending private-region grants (instruction/stack fetches)
        for (int i = 0; i < 5; ++i) {
            if (priv_g_pend[i]) {
                dut.t_grant_valid |= (1u << i);
                set_grant(i, priv_g_perm[i], r64(priv_g_addr[i]));
                priv_g_pend[i] = false;
            }
        }

        // First half-cycle eval to read outputs
        dut.t_acq_ready = 0x1F;
        dut.t_rel_ready = 0x1F;
        dut.clk = 0; dut.eval();

        if (!dut.hub_swmr_ok) swmr_violations++;
        if (dut.hub_snoop_timeout) {
            std::fprintf(stderr, "SNOOP_TIMEOUT at cyc=%d\n", cyc);
            return 3;
        }

        for (int s = 0; s < 16; ++s) { if (excl_hold[s] > 0) excl_hold[s]--; }

        // 1. Handle hub GRANT completion -> deliver to requesting tile + grantAck
        if (hub_busy && dut.hub_grant_valid) {
            int gm = (int)dut.hub_grant_master;
            dut.t_grant_valid |= (1u << gm);
            set_grant(gm, hub_excl ? 3 : 1, dut.hub_grant_data);
            dut.hub_en_gack = 1;
            if (hub_excl) excl_hold[(hub_pa - SH_BASE) >> 3] = 12;
            hub_busy = false;
            probe_sent_mask = 0;
            probe_acked_mask = 0;
            hub_grants++;
        }

        // 2. Handle hub PROBE phase -> send CohProbe to sharers & collect CohRel probeAcks
        if (hub_busy && dut.hub_probe_valid) {
            uint8_t pm = dut.hub_probe_mask & 0x1F;
            uint64_t ppa = SH_BASE + ((uint64_t)dut.hub_probe_set << 3);
            uint8_t cap = hub_excl ? 0 : 1;
            bool acked_this_cyc = false;
            for (int j = 0; j < 5; ++j) {
                if (!(pm & (1u << j))) continue;
                if (mutate_drop_probe && j == 1 && ppa == SH_BASE + 0x08) {
                    // Real mutation: suppress CohProbe to dirty AArch64 owner & forge clean ack!
                    if (!acked_this_cyc) {
                        dut.hub_en_pack = 1;
                        dut.hub_pack_mid = j;
                        dut.hub_pack_hasdata = 0;
                        dut.hub_pack_data = 0;
                        acked_this_cyc = true;
                        probe_acked_mask |= (1u << j);
                    }
                    continue;
                }
                if (!(probe_sent_mask & (1u << j))) {
                    if (dut.t_probe_ready & (1u << j)) {
                        dut.t_probe_valid |= (1u << j);
                        set_probe(j, ppa, cap);
                        probe_sent_mask |= (1u << j);
                        snoop_probes++;
                    }
                } else if (!(probe_acked_mask & (1u << j))) {
                    if ((dut.t_rel_valid & (1u << j)) && get_rel_addr(j) == ppa) {
                        if (!acked_this_cyc) {
                            bool hd = (dut.t_rel_hasdata & (1u << j)) != 0;
                            uint64_t rd = get_rel_data(j);
                            if (hd) { w64(ppa, rd); dirty_wbs++; }
                            dut.hub_en_pack = 1;
                            dut.hub_pack_mid = j;
                            dut.hub_pack_hasdata = hd ? 1 : 0;
                            dut.hub_pack_data = rd;
                            acked_this_cyc = true;
                            probe_acked_mask |= (1u << j);
                        } else {
                            // Hold this tile's probe-ack CohRel until next cycle's hub_en_pack
                            dut.t_rel_ready &= ~(1u << j);
                        }
                    }
                }
            }
        }

        // 3. Handle voluntary dirty evictions (outside probe acks)
        for (int i = 0; i < 5; ++i) {
            if ((dut.t_rel_valid & (1u << i)) && (dut.t_rel_hasdata & (1u << i))) {
                uint64_t ra = get_rel_addr(i);
                if (ra < SH_BASE || ra >= SH_END) {
                    w64(ra, get_rel_data(i));
                }
            }
        }

        // 4. Arbitrate CohAcq across all 5 tiles
        // Block shared-region acquires with acq_ready=0 when hub is busy or another tile wins this cycle
        int winner_sh = -1;
        int rr_start = rr;
        for (int k = 0; k < 5; ++k) {
            int i = (rr_start + k) % 5;
            if (!(dut.t_acq_valid & (1u << i))) continue;
            uint64_t a = get_acq_addr(i);
            bool is_sh = (a >= SH_BASE && a < SH_END);
            if (!is_sh) {
                priv_g_pend[i] = true;
                priv_g_addr[i] = a;
                priv_g_perm[i] = get_acq_perm(i);
            } else {
                int sh_set = (int)((a - SH_BASE) >> 3);
                if (!hub_busy && dut.hub_rdy_submit && winner_sh < 0 && excl_hold[sh_set] == 0) {
                    winner_sh = i;
                    hub_busy = true;
                    hub_owner = i;
                    hub_pa = a;
                    hub_excl = (get_acq_perm(i) == 3);
                    probe_sent_mask = 0;
                    probe_acked_mask = 0;
                    dut.hub_en_submit = 1;
                    dut.hub_sub_mid = i;
                    dut.hub_sub_set = (a - SH_BASE) >> 3;
                    dut.hub_sub_excl = hub_excl ? 1 : 0;
                    rr = (i + 1) % 5;
                } else {
                    dut.t_acq_ready &= ~(1u << i);
                }
            }
        }

        // Re-evaluate combinational inputs before rising clock edge
        dut.eval();
        dut.clk = 1; dut.eval();

        if (dut.t_halted == 0x1F) break;
    }

    // Flush peek lines 0..3 from hub (and also trigger final read of LINE_DONE from hub)
    uint64_t line_turn = 0, line_data = 0, line_atom = 0, line_done = 0, line_elev = 0;
    auto peek_hub = [&](int s) -> uint64_t {
        dut.hub_peek_set = s; dut.clk = 0; dut.eval(); return dut.hub_peek_val;
    };
    // Note: Tile 0 wrote LINE_DONE into its own dirty L1D; probe Tile 0 to flush LINE_DONE back to hub!
    dut.hub_en_submit = 0; dut.hub_en_pack = 0; dut.hub_en_gack = 0; dut.t_probe_valid = 0; dut.t_grant_valid = 0;
    for (int f = 0; f < 46; ++f) {
        dut.clk = 0; dut.eval();
        if (f == 1) { dut.t_probe_valid = 0x1F; for (int i = 0; i < 5; ++i) set_probe(i, SH_BASE + 0x18, 0); }
        else if (f == 6) { dut.t_probe_valid = 0x1F; for (int i = 0; i < 5; ++i) set_probe(i, SH_BASE + 0x08, 0); }
        else if (f == 11) { dut.t_probe_valid = 0x1F; for (int i = 0; i < 5; ++i) set_probe(i, SH_BASE + 0x10, 0); }
        else if (f == 16) { dut.t_probe_valid = 0x1F; for (int i = 0; i < 5; ++i) set_probe(i, SH_BASE + 0x00, 0); }
        else if (f == 21) { dut.t_probe_valid = 0x1F; for (int i = 0; i < 5; ++i) set_probe(i, SH_BASE + 0x20, 0); }
        else dut.t_probe_valid = 0;
        for (int i = 0; i < 5; ++i) {
            if ((dut.t_rel_valid & (1u << i)) && (dut.t_rel_hasdata & (1u << i))) {
                w64(get_rel_addr(i), get_rel_data(i));
            }
        }
        dut.eval(); dut.clk = 1; dut.eval();
    }
    line_turn = r64(SH_BASE + 0x00);
    line_data = r64(SH_BASE + 0x08);
    line_atom = r64(SH_BASE + 0x10);
    line_done = r64(SH_BASE + 0x18);
    line_elev = r64(SH_BASE + 0x20);
    if (line_turn == 0) line_turn = peek_hub(0);
    if (line_data == init_data) line_data = peek_hub(1);
    if (line_atom == init_atom) line_atom = peek_hub(2);
    if (line_elev == 0) line_elev = peek_hub(4);

    std::printf("HALTED_MASK=0x%x SWMR_VIOL=%llu PROBES=%llu DIRTY_WBS=%llu HUB_GRANTS=%llu\n",
                (unsigned)dut.t_halted, (unsigned long long)swmr_violations,
                (unsigned long long)snoop_probes, (unsigned long long)dirty_wbs,
                (unsigned long long)hub_grants);
    std::printf("COMMITS=%llu,%llu,%llu,%llu,%llu\n",
                (unsigned long long)dut.t_commits_0, (unsigned long long)dut.t_commits_1,
                (unsigned long long)dut.t_commits_2, (unsigned long long)dut.t_commits_3,
                (unsigned long long)dut.t_commits_4);
    std::printf("TURN=%llu DATA=0x%016llx ATOM=0x%016llx DONE=0x%016llx ELEV=0x%llx\n",
                (unsigned long long)line_turn, (unsigned long long)line_data,
                (unsigned long long)line_atom, (unsigned long long)line_done,
                (unsigned long long)line_elev);
    return (dut.t_halted == 0x1F) ? 0 : 1;
}
"""


def _env() -> dict[str, str]:
    env = dict(os.environ)
    extra = [
        str(Path.home() / p)
        for p in ("tools/bsc/bin", "tools/oss-cad-suite/bin", ".local/bin")
        if (Path.home() / p).is_dir()
    ]
    if extra:
        env["PATH"] = ":".join(extra + [env.get("PATH", "")])
    return env


def _lds(arch: str, base: int) -> str:
    return (
        f"OUTPUT_ARCH({arch})\nENTRY(_start)\nSECTIONS {{\n"
        f"  . = 0x{base:08x};\n"
        f"  .text : {{ *(.text.init) *(.text*) }}\n"
        f"  .rodata : {{ *(.rodata*) }}\n"
        f"  .data : {{ *(.data*) }}\n"
        f"  .bss : {{ *(.bss*) }}\n"
        f"  /DISCARD/ : {{ *(.MIPS.options) *(.MIPS.*) *(.reginfo) *(.pdr) *(.mdebug*) *(.eh_frame*) *(.comment) *(.note*) }}\n"
        f"}}\n"
    )


def _namespace_submodules(sv_text: str, keep_top: str, prefix: str) -> str:
    mods = re.findall(r"^\s*module\s+([A-Za-z_][A-Za-z0-9_]*)\b", sv_text, re.M)
    out = sv_text
    for m in sorted(set(mods), key=len, reverse=True):
        if m == keep_top:
            continue
        out = re.sub(rf"\b{re.escape(m)}\b", f"{prefix}_{m}", out)
    return out


def build_bins(td: Path, env: dict[str, str]) -> list[Path]:
    bins: list[Path] = []
    # 0: RV64
    (td / "rv.S").write_text(RV_START); (td / "rv.c").write_text(RV_C); (td / "rv.ld").write_text(_lds("riscv", 0x80000000))
    subprocess.run(["riscv64-linux-gnu-gcc", "-march=rv64ima_zicsr", "-mabi=lp64", "-O2", "-ffreestanding",
                    "-nostdlib", "-nostartfiles", "-fno-stack-protector", "-mcmodel=medany",
                    "-T", str(td / "rv.ld"), str(td / "rv.S"), str(td / "rv.c"), "-o", str(td / "rv.elf")], check=True, env=env)
    subprocess.run(["riscv64-linux-gnu-objcopy", "-O", "binary", str(td / "rv.elf"), str(td / "rv.bin")], check=True, env=env)
    bins.append(td / "rv.bin")

    # 1: AArch64
    (td / "aa.S").write_text(AA_START); (td / "aa.c").write_text(AA_C); (td / "aa.ld").write_text(_lds("aarch64", 0x80002000))
    subprocess.run(["aarch64-linux-gnu-gcc", "-march=armv8.1-a", "-O2", "-ffreestanding",
                    "-nostdlib", "-nostartfiles", "-fno-stack-protector", "-mgeneral-regs-only",
                    "-T", str(td / "aa.ld"), str(td / "aa.S"), str(td / "aa.c"), "-o", str(td / "aa.elf")], check=True, env=env)
    subprocess.run(["aarch64-linux-gnu-objcopy", "-O", "binary", str(td / "aa.elf"), str(td / "aa.bin")], check=True, env=env)
    bins.append(td / "aa.bin")

    # 2: LoongArch64
    (td / "la.S").write_text(LA_START); (td / "la.c").write_text(LA_C); (td / "la.ld").write_text(_lds("loongarch", 0x80004000))
    subprocess.run(["loongarch64-linux-gnu-gcc", "-O2", "-ffreestanding", "-nostdlib", "-nostartfiles",
                    "-fno-stack-protector", "-mno-lsx", "-mno-lasx",
                    "-T", str(td / "la.ld"), str(td / "la.S"), str(td / "la.c"), "-o", str(td / "la.elf")], check=True, env=env)
    subprocess.run(["loongarch64-linux-gnu-objcopy", "-O", "binary", str(td / "la.elf"), str(td / "la.bin")], check=True, env=env)
    bins.append(td / "la.bin")

    # 3: MIPS64r6
    (td / "mp.S").write_text(MP_START); (td / "mp.c").write_text(MP_C); (td / "mp.ld").write_text(_lds("mips", 0x80006000))
    mflags = ["clang", "--target=mips64el-linux-gnuabi64", "-march=mips64r6", "-mabi=64",
              "-O2", "-ffreestanding", "-fno-pic", "-mno-abicalls", "-fno-stack-protector", "-c"]
    subprocess.run([*mflags, str(td / "mp.S"), "-o", str(td / "mp_s.o")], check=True, env=env)
    subprocess.run([*mflags, str(td / "mp.c"), "-o", str(td / "mp_c.o")], check=True, env=env)
    subprocess.run(["ld.lld", "-T", str(td / "mp.ld"), str(td / "mp_s.o"), str(td / "mp_c.o"), "-o", str(td / "mp.elf")], check=True, env=env)
    nm_out = subprocess.check_output(["llvm-nm", str(td / "mp.elf")], text=True, env=env)
    m_start = re.search(r"^([0-9a-fA-F]+)\s+[Tt]\s+_start$", nm_out, re.M)
    assert m_start and int(m_start.group(1), 16) == 0x80006000, f"mp.elf _start misaligned:\n{nm_out}"
    subprocess.run(["llvm-objcopy", "-O", "binary", str(td / "mp.elf"), str(td / "mp.bin")], check=True, env=env)
    bins.append(td / "mp.bin")

    # 4: x86-64
    (td / "xx.S").write_text(XX_START); (td / "xx.c").write_text(XX_C); (td / "xx.ld").write_text(_lds("i386:x86-64", 0x80008000))
    subprocess.run(["gcc", "-m64", "-O2", "-ffreestanding", "-nostdlib", "-nostartfiles",
                    "-fno-stack-protector", "-mno-sse", "-mno-sse2", "-mno-mmx", "-mno-red-zone",
                    "-fno-pie", "-fno-pic", "-no-pie", "-fcf-protection=none", "-mcmodel=large",
                    "-T", str(td / "xx.ld"), str(td / "xx.S"), str(td / "xx.c"), "-o", str(td / "xx.elf")], check=True, env=env)
    subprocess.run(["objcopy", "-O", "binary", str(td / "xx.elf"), str(td / "xx.bin")], check=True, env=env)
    bins.append(td / "xx.bin")
    return bins


def golden_expected() -> tuple[int, int, int]:
    d = INIT_DATA
    for xk, addk in [(0x1111, 0x101), (0x2222, 0x202), (0x3333, 0x303), (0x4444, 0x404), (0x5555, 0x505)]:
        d = ((d ^ xk) + addk) & 0xFFFFFFFFFFFFFFFF
    a = (INIT_ATOM + 0x1000 + 0x2000 + 0x3000 + 0x4000 + 0x5000) & 0xFFFFFFFFFFFFFFFF
    return d, a, (d ^ a)


def main() -> int:
    env = _env()
    with tempfile.TemporaryDirectory(prefix="xr_5isa_smp_") as d:
        td = Path(d)
        bins = build_bins(td, env)

        # Compile BSV mkRvCohTile64 & mkHetero5CohHub -> Verilog
        (td / "Hetero5Hub.bsv").write_text(HUB_BSV, encoding="utf-8")
        subprocess.run(
            ["bsc", "-u", "-verilog", "-vdir", str(td), "-bdir", str(td),
             "-p", f"+:{REPOS}/rvcore/hwsrc:{REPOS}/xrabi/hwsrc:{REPOS}/xrmath/hwsrc",
             f"{REPOS}/rvcore/hwsrc/RvCohTile.bsv"],
            check=True, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        subprocess.run(
            ["bsc", "-u", "-verilog", "-vdir", str(td), "-bdir", str(td),
             "-p", f"+:{REPOS}/ipcoh/packages/cohdir/hwsrc:{REPOS}/xrabi/hwsrc:{REPOS}/xrmath/hwsrc",
             str(td / "Hetero5Hub.bsv")],
            check=True, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )

        # Copy & namespace Chisel tile submodules so all 4 coexist cleanly with zero duplicate modules
        rtl_files = [td / "mkRvCohTile64.v", td / "mkHetero5CohHub.v"]
        for repo, top, pfx in [
            ("aacore", "AaCoreTile", "aa"),
            ("lacore", "LaCoreTile", "la"),
            ("mpcore", "MpCoreTile", "mp"),
            ("xxcore", "XxCoreTile", "xx"),
        ]:
            src = (REPOS / repo / "rtl" / f"{top}.sv").read_text(encoding="utf-8")
            dst = td / f"{top}.sv"
            dst.write_text(_namespace_submodules(src, top, pfx), encoding="utf-8")
            rtl_files.append(dst)

        top_sv = td / "Hetero5SmpTop.sv"
        top_sv.write_text(TOP_SV, encoding="utf-8")
        tb_cpp = td / "tb.cpp"
        tb_cpp.write_text(CPP_TB, encoding="utf-8")

        obj = td / "obj"
        bsc_bin = shutil.which("bsc", path=env["PATH"])
        assert bsc_bin, "bsc not found in PATH"
        bsc_vlib = Path(bsc_bin).resolve().parent.parent / "lib" / "Verilog"
        vres = subprocess.run(
            ["verilator", "--cc", "--exe", "--build", "-j", "4", "-Wno-fatal",
             "-y", str(bsc_vlib), "--top-module", "Hetero5SmpTop", "--Mdir", str(obj), "-o", "sim",
             str(top_sv), *[str(f) for f in rtl_files], str(tb_cpp)],
            env=env, text=True, capture_output=True,
        )
        if vres.returncode != 0:
            raise RuntimeError(f"Verilator build failed rc={vres.returncode}\n{vres.stderr[-2000:]}")

        def run_sim(extra: list[str] | None = None) -> tuple[int, dict[str, str]]:
            res = subprocess.run([str(obj / "sim"), *[str(b) for b in bins], *(extra or [])],
                                 text=True, capture_output=True, timeout=60)
            vals = dict(re.findall(r"([A-Z0-9_]+)=([^\s]+)", res.stdout))
            return res.returncode, vals

        rc, good = run_sim()
        exp_data, exp_atom, exp_done = golden_expected()
        assert rc == 0, f"5-ISA SMP failed rc={rc} vals={good}"
        assert int(good["HALTED_MASK"], 0) == 0x1F, f"Not all 5 tiles halted: {good}"
        assert int(good["SWMR_VIOL"], 0) == 0, f"SWMR violated: {good}"
        assert int(good["PROBES"], 0) >= 8, f"Expected >=8 cross-ISA CohProbes: {good}"
        assert int(good["DIRTY_WBS"], 0) >= 5, f"Expected >=5 cross-ISA dirty writebacks: {good}"
        assert int(good["TURN"], 0) == 5, f"Token ring incomplete: {good}"
        assert int(good["DATA"], 0) == exp_data, f"DATA mismatch: {good['DATA']} vs 0x{exp_data:016x}"
        assert int(good["ATOM"], 0) == exp_atom, f"ATOM mismatch: {good['ATOM']} vs 0x{exp_atom:016x}"
        assert int(good["DONE"], 0) == exp_done, f"DONE mismatch: {good['DONE']} vs 0x{exp_done:016x}"
        assert int(good["ELEV"], 0) == 0x1F, f"Not all 5 tiles completed Big-tier elevation: {good}"

        # Real snoop-invalidation mutation test: drop CohProbe to dirty AArch64 owner -> stale LINE_DATA!
        mrc, mut = run_sim(["--mutate-drop-probe"])
        mut_data = int(mut.get("DATA", "0"), 0)
        mut_done = int(mut.get("DONE", "0"), 0)
        if mrc == 0 and mut_data == exp_data and mut_done == exp_done:
            raise AssertionError(f"SNOOP MUTATION SURVIVED: {mut}")

        print(
            f"HETERO_5ISA_COHERENT_SMP_PASS "
            f"(5/5 tiles halted=[RV64,AArch64,LA64,MIPS64r6,x86-64], commits={good['COMMITS']}, "
            f"swmr_viol=0, probes={good['PROBES']}, dirty_wbs={good['DIRTY_WBS']}, hub_grants={good['HUB_GRANTS']}, "
            f"data=0x{exp_data:016x}, atom=0x{exp_atom:016x}, done=0x{exp_done:016x}, elev=0x1f, "
            f"mut_drop_probe_data=0x{mut_data:016x} KILLED)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
