#!/usr/bin/env python3
"""Zero-shadow Lean 4 kernel Burch-Dill refinement on Yosys-lifted 3-stage RvBurchDillPipe.sv."""
from __future__ import annotations

import pathlib
import tempfile
import time

from xirang.formal import emit_lean4_bundle, lift_verilog_to_tickir
from xirang.formal.lean4 import find_lake

# Ensure lake builds RvBurchDillProof.lean cleanly with 0 sorry / 0 axiom
PROOF_LEAN = r"""import OxrLean.Rvburchdillpipe
import OxrLean.BurchDill
import Std.Tactic.BVDecide

namespace OxrLean.RvBurchDillProof

open OxrLean.Rvburchdillpipe
open OxrLean.BurchDill

set_option maxHeartbeats 2000000

/-- Architectural projection of the 3-stage speculative pipeline. -/
structure RvArchState where
  pc     : BitVec 64
  r1     : BitVec 64
  r2     : BitVec 64
  r3     : BitVec 64
  mtvec  : BitVec 64
  mepc   : BitVec 64
  mcause : BitVec 64
  deriving Repr, DecidableEq

/-- Standalone golden ISA step for RV64I + Branch + JAL/JALR + CSR/Trap (x0..x3). -/
def readGpr (a : RvArchState) (r : BitVec 2) : BitVec 64 :=
  if r == 1#2 then a.r1
  else if r == 2#2 then a.r2
  else if r == 3#2 then a.r3
  else 0#64

def writeGpr (a : RvArchState) (r : BitVec 2) (v : BitVec 64) : RvArchState :=
  if r == 1#2 then { a with r1 := v }
  else if r == 2#2 then { a with r2 := v }
  else if r == 3#2 then { a with r3 := v }
  else a

def isaStep4 (a : RvArchState) (insn : BitVec 32) : RvArchState :=
  let op    := BitVec.extractLsb' 0 7 insn
  let rd    := BitVec.extractLsb' 7 2 insn
  let f3    := BitVec.extractLsb' 12 3 insn
  let rs1   := BitVec.extractLsb' 15 2 insn
  let rs2   := BitVec.extractLsb' 20 2 insn
  let csrA  := BitVec.extractLsb' 20 12 insn
  let sh6   := BitVec.extractLsb' 20 6 insn
  let subF  := BitVec.extractLsb' 30 1 insn
  let immI  := BitVec.signExtend 64 (BitVec.extractLsb' 20 12 insn)
  let immB  := BitVec.signExtend 64 (
    (BitVec.extractLsb' 31 1 insn) ++ (BitVec.extractLsb' 7 1 insn) ++
    (BitVec.extractLsb' 25 6 insn) ++ (BitVec.extractLsb' 8 4 insn) ++ 0#1)
  let immU  := BitVec.signExtend 64 ((BitVec.extractLsb' 12 20 insn) ++ 0#12)
  let immJ  := BitVec.signExtend 64 (
    (BitVec.extractLsb' 31 1 insn) ++ (BitVec.extractLsb' 12 8 insn) ++
    (BitVec.extractLsb' 20 1 insn) ++ (BitVec.extractLsb' 21 10 insn) ++ 0#1)
  let v1    := readGpr a rs1
  let v2    := readGpr a rs2
  let pc4   := a.pc + 4#64
  let csrOld :=
    if csrA == 0x305#12 then a.mtvec
    else if csrA == 0x341#12 then a.mepc
    else if csrA == 0x342#12 then a.mcause
    else 0#64
  let csrNew :=
    if f3 == 1#3 then v1
    else if f3 == 2#3 then csrOld ||| v1
    else if f3 == 3#3 then csrOld &&& (~~~v1)
    else csrOld
  let brTaken :=
    if f3 == 0#3 then v1 == v2
    else if f3 == 1#3 then v1 != v2
    else if f3 == 4#3 then BitVec.slt v1 v2
    else if f3 == 5#3 then BitVec.sle v2 v1
    else if f3 == 6#3 then BitVec.ult v1 v2
    else if f3 == 7#3 then BitVec.ule v2 v1
    else false
  let opiRes :=
    if f3 == 0#3 then v1 + immI
    else if f3 == 2#3 then if BitVec.slt v1 immI then 1#64 else 0#64
    else if f3 == 3#3 then if BitVec.ult v1 immI then 1#64 else 0#64
    else if f3 == 4#3 then v1 ^^^ immI
    else if f3 == 6#3 then v1 ||| immI
    else if f3 == 7#3 then v1 &&& immI
    else if f3 == 1#3 then v1 <<< sh6
    else if (f3 == 5#3) && (subF == 1#1) then BitVec.sshiftRight' v1 sh6
    else v1 >>> sh6
  let shR := BitVec.extractLsb' 0 6 v2
  let opRes :=
    if f3 == 0#3 then if subF == 1#1 then v1 - v2 else v1 + v2
    else if f3 == 1#3 then v1 <<< shR
    else if f3 == 2#3 then if BitVec.slt v1 v2 then 1#64 else 0#64
    else if f3 == 3#3 then if BitVec.ult v1 v2 then 1#64 else 0#64
    else if f3 == 4#3 then v1 ^^^ v2
    else if f3 == 5#3 then if subF == 1#1 then BitVec.sshiftRight' v1 shR else v1 >>> shR
    else if f3 == 6#3 then v1 ||| v2
    else v1 &&& v2
  let isLui   := op == 0x37#7
  let isAuipc := op == 0x17#7
  let isJal   := op == 0x6f#7
  let isJalr  := op == 0x67#7
  let isBr    := op == 0x63#7
  let isOpi   := op == 0x13#7
  let isOp    := op == 0x33#7
  let isSys   := op == 0x73#7
  let isEcall := isSys && (f3 == 0#3) && (insn == 0x00000073#32)
  let isMret  := isSys && (f3 == 0#3) && (insn == 0x30200073#32)
  let isCsrr  := isSys && (f3 != 0#3)
  let wbEn    := isLui || isAuipc || isJal || isJalr || isOpi || isOp || isCsrr
  let wdata   :=
    if isLui then immU
    else if isAuipc then a.pc + immU
    else if isJal || isJalr then pc4
    else if isOpi then opiRes
    else if isOp then opRes
    else if isCsrr then csrOld
    else 0#64
  let nextPc :=
    if isJal then a.pc + immJ
    else if isJalr then (v1 + immI) &&& (~~~1#64)
    else if isBr && brTaken then a.pc + immB
    else if isEcall then a.mtvec &&& (~~~3#64)
    else if isMret then a.mepc
    else pc4
  let a1 := if wbEn then writeGpr a rd wdata else a
  let a2 :=
    if isEcall then { a1 with mepc := a.pc, mcause := 11#64 }
    else if isCsrr then
      if csrA == 0x305#12 then { a1 with mtvec := csrNew }
      else if csrA == 0x341#12 then { a1 with mepc := csrNew }
      else if csrA == 0x342#12 then { a1 with mcause := csrNew }
      else a1
    else a1
  { a2 with pc := nextPc }

/-- Flush input: clock active, no reset, no stall, no fetch. -/
def flushIn : Input := {
  clk := 0#1
  rst := 0#1
  stall := 0#1
  fetch_en := 0#1
  imem_insn := 0x00000013#32
}

def pipeFlushStep (s : State) : State := next s flushIn

def projArch (s : State) : RvArchState := {
  pc     := s.st_fetch_pc
  r1     := s.st_reg_1
  r2     := s.st_reg_2
  r3     := s.st_reg_3
  mtvec  := s.st_mtvec
  mepc   := s.st_mepc
  mcause := s.st_mcause
}

def absFlush (s : State) : RvArchState :=
  projArch (pipeFlushStep (pipeFlushStep s))

def PipeInv (s : State) : Prop :=
  (s.st_ex_valid = 1#1 -> s.st_fetch_pc = s.st_ex_pc + 4#64)

def pipeNextNoRst (s : State) (i : Input) : State :=
  next s { i with rst := 0#1 }

def stepInsn (s : State) (i : Input) : Option (BitVec 32) :=
  let s' := pipeNextNoRst s i
  if i.stall == 1#1 then none
  else if i.fetch_en == 0#1 then none
  else if s'.st_ex_valid == 1#1 then some i.imem_insn
  else none

theorem rvpipe_inv_preserved (s : State) (i : Input) (h : PipeInv s) :
    PipeInv (pipeNextNoRst s i) := by
  cases s; cases i
  simp only [PipeInv, pipeNextNoRst, next] at *
  bv_decide (config := { timeout := 60 })

def stepCond (s : State) (i : Input) : Bool :=
  (!(i.stall == 1#1)) && (!(i.fetch_en == 0#1)) && ((pipeNextNoRst s i).st_ex_valid == 1#1)

def archStepIf (s : State) (i : Input) : RvArchState :=
  if stepCond s i then isaStep4 (absFlush s) i.imem_insn else absFlush s

private theorem nextArchOpt_eq_archStepIf (s : State) (i : Input) :
    nextArchOpt isaStep4 (absFlush s) (stepInsn s i) = archStepIf s i := by
  unfold stepInsn archStepIf stepCond nextArchOpt
  cases h1 : (i.stall == 1#1) <;> cases h2 : (i.fetch_en == 0#1) <;> cases h3 : ((pipeNextNoRst s i).st_ex_valid == 1#1) <;> simp [h1, h2, h3]

private theorem bd_pc (s : State) (i : Input) (h : PipeInv s) :
    (absFlush (pipeNextNoRst s i)).pc = (archStepIf s i).pc := by
  cases s; cases i
  simp only [absFlush, pipeFlushStep, flushIn, projArch, pipeNextNoRst, archStepIf, stepCond, isaStep4, PipeInv, next, readGpr, writeGpr] at *
  bv_decide (config := { timeout := 60 })

private theorem bd_r1 (s : State) (i : Input) (h : PipeInv s) :
    (absFlush (pipeNextNoRst s i)).r1 = (archStepIf s i).r1 := by
  cases s; cases i
  simp only [absFlush, pipeFlushStep, flushIn, projArch, pipeNextNoRst, archStepIf, stepCond, isaStep4, PipeInv, next, readGpr, writeGpr] at *
  bv_decide (config := { timeout := 60 })

private theorem bd_r2 (s : State) (i : Input) (h : PipeInv s) :
    (absFlush (pipeNextNoRst s i)).r2 = (archStepIf s i).r2 := by
  cases s; cases i
  simp only [absFlush, pipeFlushStep, flushIn, projArch, pipeNextNoRst, archStepIf, stepCond, isaStep4, PipeInv, next, readGpr, writeGpr] at *
  bv_decide (config := { timeout := 60 })

private theorem bd_r3 (s : State) (i : Input) (h : PipeInv s) :
    (absFlush (pipeNextNoRst s i)).r3 = (archStepIf s i).r3 := by
  cases s; cases i
  simp only [absFlush, pipeFlushStep, flushIn, projArch, pipeNextNoRst, archStepIf, stepCond, isaStep4, PipeInv, next, readGpr, writeGpr] at *
  bv_decide (config := { timeout := 60 })

private theorem bd_mtvec (s : State) (i : Input) (h : PipeInv s) :
    (absFlush (pipeNextNoRst s i)).mtvec = (archStepIf s i).mtvec := by
  cases s; cases i
  simp only [absFlush, pipeFlushStep, flushIn, projArch, pipeNextNoRst, archStepIf, stepCond, isaStep4, PipeInv, next, readGpr, writeGpr] at *
  bv_decide (config := { timeout := 60 })

private theorem bd_mepc (s : State) (i : Input) (h : PipeInv s) :
    (absFlush (pipeNextNoRst s i)).mepc = (archStepIf s i).mepc := by
  cases s; cases i
  simp only [absFlush, pipeFlushStep, flushIn, projArch, pipeNextNoRst, archStepIf, stepCond, isaStep4, PipeInv, next, readGpr, writeGpr] at *
  bv_decide (config := { timeout := 60 })

private theorem bd_mcause (s : State) (i : Input) (h : PipeInv s) :
    (absFlush (pipeNextNoRst s i)).mcause = (archStepIf s i).mcause := by
  cases s; cases i
  simp only [absFlush, pipeFlushStep, flushIn, projArch, pipeNextNoRst, archStepIf, stepCond, isaStep4, PipeInv, next, readGpr, writeGpr] at *
  bv_decide (config := { timeout := 60 })

def rvPipeBD : BurchDillSpec State Input RvArchState (BitVec 32) := {
  pStep      := pipeNextNoRst
  flushStep  := pipeFlushStep
  flushDepth := 2
  projArch   := projArch
  aStep      := isaStep4
  stepInsn   := stepInsn
  inv        := PipeInv
}

theorem rvpipe_burch_dill_step (s : State) (i : Input) (h : PipeInv s) :
    rvPipeBD.absFlush (rvPipeBD.pStep s i) =
      nextArchOpt rvPipeBD.aStep (rvPipeBD.absFlush s) (rvPipeBD.stepInsn s i) := by
  change absFlush (pipeNextNoRst s i) = nextArchOpt isaStep4 (absFlush s) (stepInsn s i)
  rw [nextArchOpt_eq_archStepIf]
  have hpc := bd_pc s i h
  have hr1 := bd_r1 s i h
  have hr2 := bd_r2 s i h
  have hr3 := bd_r3 s i h
  have hmt := bd_mtvec s i h
  have hme := bd_mepc s i h
  have hmc := bd_mcause s i h
  cases h1 : absFlush (pipeNextNoRst s i)
  cases h2 : archStepIf s i
  rw [h1, h2] at hpc hr1 hr2 hr3 hmt hme hmc
  simp_all

/-- Unbounded trace Burch-Dill refinement over arbitrary input streams & all 2^32 encodings. -/
theorem rvpipe_unbounded_trace_refinement
    (s0 : State) (tr : List Input) (hs0 : PipeInv s0) :
    rvPipeBD.absFlush (runPipe pipeNextNoRst s0 tr) =
      runArch isaStep4 (rvPipeBD.absFlush s0) (retiredInsns pipeNextNoRst stepInsn s0 tr) :=
  burch_dill_unbounded_trace rvPipeBD rvpipe_inv_preserved rvpipe_burch_dill_step s0 tr hs0

end OxrLean.RvBurchDillProof
"""


def _check_sv(sv_path: pathlib.Path, work: pathlib.Path, tag: str) -> tuple[bool, float, str]:
    t0 = time.perf_counter()
    mod = lift_verilog_to_tickir(sv_path, top="RvBurchDillPipe", flatten_memories=False)
    assert mod.check_well_formed() == []
    pkg = work / f"lean_{tag}"
    bundle = emit_lean4_bundle(mod, pkg)
    proof_f = pkg / "OxrLean" / "RvBurchDillProof.lean"
    proof_f.write_text(PROOF_LEAN, encoding="utf-8")
    root_f = pkg / "OxrLean.lean"
    root_f.write_text(root_f.read_text(encoding="utf-8") + "import OxrLean.RvBurchDillProof\n", encoding="utf-8")
    for f in (*bundle.files, proof_f):
        body = f.read_text(encoding="utf-8")
        assert "sorry" not in body and "axiom " not in body, f"forbidden token in {f}"
    lake = find_lake()
    assert lake, "lake not found"
    import subprocess
    proc = subprocess.run(
        [lake, "build", "OxrLean.RvBurchDillProof"],
        cwd=pkg,
        capture_output=True,
        text=True,
        check=False,
    )
    dt = time.perf_counter() - t0
    return proc.returncode == 0, dt, (proc.stdout + proc.stderr)


def _resolve_rv_pipe(work: pathlib.Path) -> pathlib.Path:
    repo_root = pathlib.Path(__file__).resolve().parents[1]
    cands = [
        repo_root.parent / "rvcore" / "rtl" / "RvBurchDillPipe.sv",
        pathlib.Path.home() / "xr" / "repos" / "rvcore" / "rtl" / "RvBurchDillPipe.sv",
        repo_root / "rvcore" / "rtl" / "RvBurchDillPipe.sv",
    ]
    for c in cands:
        if c.is_file():
            return c
    import subprocess
    clone_dir = work / "rvcore_ci"
    subprocess.run(
        ["git", "clone", "--depth", "1", "https://github.com/OpenXiRang/rvcore.git", str(clone_dir)],
        check=True,
    )
    sv = clone_dir / "rtl" / "RvBurchDillPipe.sv"
    assert sv.is_file(), f"missing {sv} after cloning OpenXiRang/rvcore"
    return sv


def main() -> int:
    lake = find_lake()
    assert lake, "lake not found"

    with tempfile.TemporaryDirectory(prefix="xr_bd_") as td:
        work = pathlib.Path(td)
        sv_path = _resolve_rv_pipe(work)
        ok, dt, log = _check_sv(sv_path, work, "gold")
        if not ok:
            print(f"[FAIL] Golden Burch-Dill proof failed in {dt:.1f}s:\n{log[-2000:]}")
            return 1
        print(f"[PASS] Yosys-lifted RvBurchDillPipe.sv kernel Burch-Dill proof PASSED in {dt:.1f}s (0 sorry / 0 axiom)")

        raw = sv_path.read_text(encoding="utf-8")
        mutants = [
            ("drop_wb_ex_forwarding", "wire [63:0] ex_v1 = fwd1 ? wb_data : rf_v1;", "wire [63:0] ex_v1 = rf_v1;"),
            ("forward_x0_hazard", "wire        fwd1  = wb_valid && (wb_rd != 2'd0) && (wb_rd == rs1);", "wire        fwd1  = wb_valid && (wb_rd == rs1);"),
            ("missing_branch_squash", "        if (redirect) begin\n          ex_valid <= 1'b0;", "        if (redirect) begin\n          ex_valid <= 1'b1;"),
            ("sra_unsigned_ternary_bug", "wire signed [63:0] op_sra  = $signed(ex_v1) >>> sh_r;", "wire [63:0]        op_sra  = ex_v1 >> sh_r;"),
        ]
        killed = 0
        for mname, old, new in mutants:
            assert old in raw, f"mutant pattern missing: {mname}"
            msv = work / f"{mname}.sv"
            msv.write_text(raw.replace(old, new, 1), encoding="utf-8")
            mok, mdt, mlog = _check_sv(msv, work, mname)
            low = mlog.lower()
            assert "invalid field" not in low, f"schema error in mutant {mname}:\n{mlog}"
            assert "unknown identifier" not in low, f"identifier error in mutant {mname}:\n{mlog}"
            if not mok:
                assert any(k in low for k in ("counterexample", "unsolved goals", "bv_decide", "timed out")), (
                    f"mutant {mname} failed for non-proof reason:\n{mlog[-2000:]}"
                )
                killed += 1
                print(f"[MUTANT KILLED BY LEAN 4 KERNEL] {mname} ({mdt:.1f}s)")
            else:
                print(f"[MUTANT SURVIVED] {mname} ({mdt:.1f}s)")
        assert killed == len(mutants), f"expected {len(mutants)} killed, got {killed}"
        print(f"BURCH_DILL_KERNEL_PROOF_PASS (killed={killed}/{len(mutants)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
