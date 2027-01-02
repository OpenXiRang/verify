#!/usr/bin/env python3
"""BP59 Part 1: Five-ISA unified ArchSpec zero-shadow Lean 4 refinement (RV64/AArch64/LoongArch64/MIPS64/x86-64)."""
from __future__ import annotations

import pathlib
import shutil
import subprocess
import tempfile
import time

from xirang.formal import (
    emit_lean4_bundle,
    lift_verilog_to_tickir,
    verify_tickir_roundtrip_equiv,
)

# Real synthesizable 64-bit execution-stage RTL slices matching OpenXiRang's 5 self-developed core ISAs
ISA_SPECS: list[dict[str, str]] = [
    {
        "isa": "rv64",
        "top": "Rv64ExecSlice",
        "rtl": r"""
module Rv64ExecSlice (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [2:0]  op,
    input  wire [4:0]  rd,
    input  wire [63:0] rs1_val,
    input  wire [63:0] rs2_val,
    input  wire [63:0] imm,
    output reg  [63:0] pc_q,
    output reg  [63:0] x0_q,
    output reg  [63:0] res_q
);
    wire signed [63:0] s_rs1 = rs1_val;
    wire [63:0] alu_v =
        (op == 3'd0) ? (rs1_val + rs2_val) :
        (op == 3'd1) ? (rs1_val - rs2_val) :
        (op == 3'd2) ? (rs1_val & rs2_val) :
        (op == 3'd3) ? (rs1_val | rs2_val) :
        (op == 3'd4) ? (rs1_val ^ rs2_val) :
        (op == 3'd5) ? $unsigned(s_rs1 >>> rs2_val[5:0]) :
        rs1_val;
    wire taken = (op == 3'd6) && (rs1_val == rs2_val);
    wire [63:0] next_pc  = taken ? (pc_q + imm) : (pc_q + 64'd4);
    wire [63:0] next_res = (rd == 5'd0) ? 64'd0 : alu_v;

    always @(posedge clk) begin
        if (!rst_n) begin
            pc_q  <= 64'd0;
            x0_q  <= 64'd0;
            res_q <= 64'd0;
        end else begin
            pc_q  <= next_pc;
            x0_q  <= 64'd0;
            res_q <= next_res;
        end
    end
endmodule
""",
        "proof": r"""import Std.Tactic.BVDecide
import OxrLean.Rv64execslice
import OxrLean.MultiArch

open OxrLean.Rv64execslice
open OxrLean.MultiArch

theorem rv64_rtl_refines_archspec (s : State) (i : Input)
    (hRst : i.rst_n = 1#1) :
    let ns := next s i
    let spec := rv64Step
      { pc := s.st_pc_q, x0 := 0#64, res := s.st_res_q }
      { op := i.op, rd := i.rd, rs1Val := i.rs1_val, rs2Val := i.rs2_val, imm := i.imm }
    ns.st_pc_q = spec.pc ∧ ns.st_x0_q = spec.x0 ∧ ns.st_res_q = spec.res := by
  simp only [next, rv64Step, rv64Alu, hRst]
  bv_decide
""",
        "mut_old": "wire [63:0] next_res = (rd == 5'd0) ? 64'd0 : alu_v;",
        "mut_new": "wire [63:0] next_res = alu_v;",
        "mut_name": "rv64_break_x0_guard",
    },
    {
        "isa": "aa64",
        "top": "Aa64ExecSlice",
        "rtl": r"""
module Aa64ExecSlice (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [2:0]  op,
    input  wire [4:0]  rd,
    input  wire [63:0] rs1_val,
    input  wire [63:0] rs2_val,
    input  wire [63:0] imm,
    output reg  [63:0] pc_q,
    output reg  [63:0] xzr_q,
    output reg  [63:0] res_q,
    output reg         zf_q,
    output reg         nf_q
);
    wire [63:0] alu_v =
        (op == 3'd0) ? (rs1_val + rs2_val) :
        (op == 3'd1) ? (rs1_val - rs2_val) :
        (op == 3'd2) ? (rs1_val & rs2_val) :
        (op == 3'd3) ? (rs1_val | rs2_val) :
        (op == 3'd4) ? (rs1_val ^ rs2_val) :
        rs1_val;
    wire taken = (op == 3'd6) && (rs1_val == 64'd0);
    wire [63:0] next_pc  = taken ? (pc_q + imm) : (pc_q + 64'd4);
    wire [63:0] next_res = (rd == 5'd31) ? 64'd0 : alu_v;

    always @(posedge clk) begin
        if (!rst_n) begin
            pc_q  <= 64'd0;
            xzr_q <= 64'd0;
            res_q <= 64'd0;
            zf_q  <= 1'b1;
            nf_q  <= 1'b0;
        end else begin
            pc_q  <= next_pc;
            xzr_q <= 64'd0;
            res_q <= next_res;
            zf_q  <= (alu_v == 64'd0);
            nf_q  <= alu_v[63];
        end
    end
endmodule
""",
        "proof": r"""import Std.Tactic.BVDecide
import OxrLean.Aa64execslice
import OxrLean.MultiArch

open OxrLean.Aa64execslice
open OxrLean.MultiArch

theorem aa64_rtl_refines_archspec (s : State) (i : Input)
    (hRst : i.rst_n = 1#1) :
    let ns := next s i
    let spec := aa64Step
      { pc := s.st_pc_q, xzr := 0#64, res := s.st_res_q, zf := s.st_zf_q == 1#1, nf := s.st_nf_q == 1#1 }
      { op := i.op, rd := i.rd, rs1Val := i.rs1_val, rs2Val := i.rs2_val, imm := i.imm }
    ns.st_pc_q = spec.pc ∧ ns.st_xzr_q = spec.xzr ∧ ns.st_res_q = spec.res ∧
      (ns.st_zf_q == 1#1) = spec.zf ∧ (ns.st_nf_q == 1#1) = spec.nf := by
  simp only [next, aa64Step, hRst]
  bv_decide
""",
        "mut_old": "wire [63:0] next_res = (rd == 5'd31) ? 64'd0 : alu_v;",
        "mut_new": "wire [63:0] next_res = (rd == 5'd0) ? 64'd0 : alu_v;",
        "mut_name": "aa64_wrong_xzr_index",
    },
    {
        "isa": "la64",
        "top": "La64ExecSlice",
        "rtl": r"""
module La64ExecSlice (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [2:0]  op,
    input  wire [4:0]  rd,
    input  wire [63:0] rs1_val,
    input  wire [63:0] rs2_val,
    input  wire [63:0] imm,
    output reg  [63:0] pc_q,
    output reg  [63:0] r0_q,
    output reg  [63:0] res_q
);
    wire [63:0] alu_v =
        (op == 3'd0) ? (rs1_val + rs2_val) :
        (op == 3'd1) ? (rs1_val - rs2_val) :
        (op == 3'd2) ? (rs1_val & rs2_val) :
        (op == 3'd3) ? (rs1_val | rs2_val) :
        (op == 3'd4) ? (rs1_val ^ rs2_val) :
        (op == 3'd5) ? ~(rs1_val | rs2_val) :
        rs1_val;
    wire taken = (op == 3'd6) && (rs1_val == rs2_val);
    wire [63:0] next_pc  = taken ? (pc_q + imm) : (pc_q + 64'd4);
    wire [63:0] next_res = (rd == 5'd0) ? 64'd0 : alu_v;

    always @(posedge clk) begin
        if (!rst_n) begin
            pc_q  <= 64'd0;
            r0_q  <= 64'd0;
            res_q <= 64'd0;
        end else begin
            pc_q  <= next_pc;
            r0_q  <= 64'd0;
            res_q <= next_res;
        end
    end
endmodule
""",
        "proof": r"""import Std.Tactic.BVDecide
import OxrLean.La64execslice
import OxrLean.MultiArch

open OxrLean.La64execslice
open OxrLean.MultiArch

theorem la64_rtl_refines_archspec (s : State) (i : Input)
    (hRst : i.rst_n = 1#1) :
    let ns := next s i
    let spec := la64Step
      { pc := s.st_pc_q, r0 := 0#64, res := s.st_res_q }
      { op := i.op, rd := i.rd, rs1Val := i.rs1_val, rs2Val := i.rs2_val, imm := i.imm }
    ns.st_pc_q = spec.pc ∧ ns.st_r0_q = spec.r0 ∧ ns.st_res_q = spec.res := by
  simp only [next, la64Step, hRst]
  bv_decide
""",
        "mut_old": "(op == 3'd5) ? ~(rs1_val | rs2_val) :",
        "mut_new": "(op == 3'd5) ? ~(rs1_val & rs2_val) :",
        "mut_name": "la64_nor_mutated_to_nand",
    },
    {
        "isa": "mp64",
        "top": "Mp64ExecSlice",
        "rtl": r"""
module Mp64ExecSlice (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [2:0]  op,
    input  wire [4:0]  rd,
    input  wire [63:0] rs1_val,
    input  wire [63:0] rs2_val,
    input  wire [63:0] imm,
    output reg  [63:0] pc_q,
    output reg  [63:0] zero_q,
    output reg  [63:0] res_q
);
    wire signed [63:0] s1 = rs1_val;
    wire signed [63:0] s2 = rs2_val;
    wire [63:0] alu_v =
        (op == 3'd0) ? (rs1_val + rs2_val) :
        (op == 3'd1) ? (rs1_val - rs2_val) :
        (op == 3'd2) ? (rs1_val & rs2_val) :
        (op == 3'd3) ? (rs1_val | rs2_val) :
        (op == 3'd4) ? (rs1_val ^ rs2_val) :
        (op == 3'd5) ? ((s1 < s2) ? 64'd1 : 64'd0) :
        rs1_val;
    wire taken = (op == 3'd6) && (rs1_val == rs2_val);
    wire [63:0] next_pc  = taken ? (pc_q + imm) : (pc_q + 64'd4);
    wire [63:0] next_res = (rd == 5'd0) ? 64'd0 : alu_v;

    always @(posedge clk) begin
        if (!rst_n) begin
            pc_q   <= 64'd0;
            zero_q <= 64'd0;
            res_q  <= 64'd0;
        end else begin
            pc_q   <= next_pc;
            zero_q <= 64'd0;
            res_q  <= next_res;
        end
    end
endmodule
""",
        "proof": r"""import Std.Tactic.BVDecide
import OxrLean.Mp64execslice
import OxrLean.MultiArch

open OxrLean.Mp64execslice
open OxrLean.MultiArch

theorem mp64_rtl_refines_archspec (s : State) (i : Input)
    (hRst : i.rst_n = 1#1) :
    let ns := next s i
    let spec := mp64Step
      { pc := s.st_pc_q, zero := 0#64, res := s.st_res_q }
      { op := i.op, rd := i.rd, rs1Val := i.rs1_val, rs2Val := i.rs2_val, imm := i.imm }
    ns.st_pc_q = spec.pc ∧ ns.st_zero_q = spec.zero ∧ ns.st_res_q = spec.res := by
  simp only [next, mp64Step, hRst]
  bv_decide
""",
        "mut_old": "(op == 3'd5) ? ((s1 < s2) ? 64'd1 : 64'd0) :",
        "mut_new": "(op == 3'd5) ? ((rs1_val < rs2_val) ? 64'd1 : 64'd0) :",
        "mut_name": "mp64_slt_unsigned_bug",
    },
    {
        "isa": "xx64",
        "top": "Xx64ExecSlice",
        "rtl": r"""
module Xx64ExecSlice (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [2:0]  op,
    input  wire [4:0]  rd,
    input  wire [63:0] rs1_val,
    input  wire [63:0] rs2_val,
    input  wire [63:0] imm,
    output reg  [63:0] rip_q,
    output reg  [63:0] rax_q,
    output reg         zf_q,
    output reg         sf_q,
    output reg         cf_q
);
    wire [63:0] sum_v = rs1_val + rs2_val;
    wire [63:0] alu_v =
        (op == 3'd0) ? sum_v :
        (op == 3'd1) ? (rs1_val - rs2_val) :
        (op == 3'd2) ? (rs1_val & rs2_val) :
        (op == 3'd3) ? (rs1_val | rs2_val) :
        (op == 3'd4) ? (rs1_val ^ rs2_val) :
        rs1_val;
    wire next_cf =
        (op == 3'd0) ? (sum_v < rs1_val) :
        (op == 3'd1) ? (rs1_val < rs2_val) :
        1'b0;
    wire taken = (op == 3'd6) && zf_q;
    wire [63:0] next_rip = taken ? (rip_q + imm) : (rip_q + 64'd4);
    wire _unused_rd = |rd;

    always @(posedge clk) begin
        if (!rst_n) begin
            rip_q <= 64'd0;
            rax_q <= 64'd0;
            zf_q  <= 1'b1;
            sf_q  <= 1'b0;
            cf_q  <= 1'b0;
        end else begin
            rip_q <= next_rip;
            rax_q <= alu_v;
            zf_q  <= (alu_v == 64'd0);
            sf_q  <= alu_v[63];
            cf_q  <= next_cf;
        end
    end
endmodule
""",
        "proof": r"""import Std.Tactic.BVDecide
import OxrLean.Xx64execslice
import OxrLean.MultiArch

open OxrLean.Xx64execslice
open OxrLean.MultiArch

theorem xx64_rtl_refines_archspec (s : State) (i : Input)
    (hRst : i.rst_n = 1#1) :
    let ns := next s i
    let spec := xx64Step
      { rip := s.st_rip_q, rax := s.st_rax_q, zf := s.st_zf_q == 1#1, sf := s.st_sf_q == 1#1, cf := s.st_cf_q == 1#1 }
      { op := i.op, rd := i.rd, rs1Val := i.rs1_val, rs2Val := i.rs2_val, imm := i.imm }
    ns.st_rip_q = spec.rip ∧ ns.st_rax_q = spec.rax ∧
      (ns.st_zf_q == 1#1) = spec.zf ∧ (ns.st_sf_q == 1#1) = spec.sf ∧ (ns.st_cf_q == 1#1) = spec.cf := by
  simp only [next, xx64Step, hRst]
  bv_decide
""",
        "mut_old": "(op == 3'd1) ? (rs1_val < rs2_val) :",
        "mut_new": "(op == 3'd1) ? (rs2_val < rs1_val) :",
        "mut_name": "xx64_sub_borrow_cf_inverted",
    },
]


def _check_one(spec: dict[str, str], rtl_src: str, work: pathlib.Path, *, expect_pass: bool) -> float:
    work.mkdir(parents=True, exist_ok=True)
    sv = work / f"{spec['top']}.sv"
    sv.write_text(rtl_src, encoding="utf-8", newline="\n")
    if expect_pass and shutil.which("verilator"):
        vr = subprocess.run(["verilator", "--lint-only", "-Wall", str(sv)], text=True, capture_output=True)
        assert vr.returncode == 0, f"verilator -Wall failed for {spec['isa']}: {vr.stderr}"
    mod = lift_verilog_to_tickir(sv, top=spec["top"])
    if expect_pass:
        eq = verify_tickir_roundtrip_equiv(sv, top=spec["top"])
        assert eq["ok"] and eq["z3_miter"]["ok"], f"XR-FORMAL-003 failed for {spec['isa']}: {eq}"

    ldir = work / "lean"
    emit_lean4_bundle(mod, ldir)
    proof_file = ldir / "OxrLean" / "IsaRefineProof.lean"
    proof_file.write_text(spec["proof"], encoding="utf-8", newline="\n")
    root = ldir / "OxrLean.lean"
    root.write_text(root.read_text(encoding="utf-8") + "import OxrLean.IsaRefineProof\n", encoding="utf-8", newline="\n")

    t0 = time.perf_counter()
    proc = subprocess.run(["lake", "build", "OxrLean.IsaRefineProof"], cwd=ldir, text=True, capture_output=True, timeout=180)
    dt = round(time.perf_counter() - t0, 2)
    if expect_pass:
        assert proc.returncode == 0, f"Golden Lean 4 proof failed for {spec['isa']}:\n{proc.stdout}\n{proc.stderr}"
    else:
        assert proc.returncode != 0, f"Mutant {spec['mut_name']} was NOT killed by Lean 4 kernel!"
    return dt


def main() -> int:
    killed = 0
    total_dt = 0.0
    with tempfile.TemporaryDirectory(prefix="oxr_5isa_lean4_") as td:
        base = pathlib.Path(td)
        for spec in ISA_SPECS:
            dt_g = _check_one(spec, spec["rtl"], base / f"gold_{spec['isa']}", expect_pass=True)
            total_dt += dt_g
            assert spec["mut_old"] in spec["rtl"]
            mut_rtl = spec["rtl"].replace(spec["mut_old"], spec["mut_new"], 1)
            dt_m = _check_one(spec, mut_rtl, base / f"mut_{spec['isa']}", expect_pass=False)
            killed += 1
            print(f"[5isa_lean4] {spec['isa']:5s} golden=PASS ({dt_g}s) mutant={spec['mut_name']} KILLED ({dt_m}s)", flush=True)

    print(
        f"[5isa_lean4] ZERO_SHADOW_5ISA_ARCHSPEC_REFINEMENT_PASS "
        f"(isas=5/5, mutants_killed={killed}/5, total_golden={total_dt:.2f}s)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
