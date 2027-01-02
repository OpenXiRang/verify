#!/usr/bin/env python3
"""BP57: Zero-shadow Lean 4 kernel refinement for dual-bank 2-stage retiring & checkpointed ROB."""
from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile
import time

from xirang.formal import emit_lean4_bundle, lift_verilog_to_tickir, verify_tickir_roundtrip_equiv
from xirang.formal.lean4 import find_lake

VERIFY_ROOT = pathlib.Path(__file__).resolve().parent.parent
ROB_SV = VERIFY_ROOT / "formal" / "rtl" / "OooDualBankRob.sv"

PROOF_LEAN = r"""import OxrLean.Ooodualbankrob
import OxrLean.OooRob
import Std.Tactic.BVDecide

namespace OxrLean.OooRobProof

open OxrLean.Ooodualbankrob
open OxrLean.OooRob

set_option maxHeartbeats 2000000

def projArch (s : State) : RobArchState :=
  { commitCnt := s.st_commit_cnt_r, lastCommit := s.st_last_commit_r }

def robInv (s : State) : Bool :=
  (BitVec.ule s.st_occ_r 4#3) &&
  (s.st_a0_idx == s.st_head_r + BitVec.extractLsb' 0 2 s.st_occ_r)

def stepState (s : State) (i : Input) : State := next s i
def stepOut   (s : State) (i : Input) : Output := comb s i

private theorem arch_eq {a b : RobArchState} (h1 : a.commitCnt = b.commitCnt) (h2 : a.lastCommit = b.lastCommit) : a = b := by
  cases a; cases b; simp_all

def commitEv (s : State) (i : Input) : Option (BitVec 8) :=
  let o := stepOut s i
  if o.ret_fire == 1#1 then some o.ret_tag else none

/-- 1. Dual-bank even/odd dispatch & Stage-C1 retire non-interference (T13 on lifted RTL). -/
theorem ooorob_rtl_dualbank_disjoint (s : State) (i : Input) :
    robInv s = true ->
    BitVec.ule s.st_occ_r 2#3 = true ->
    let o := stepOut s i
    (o.alloc0_bank != o.alloc1_bank) &&
    ((s.st_occ_r == 0#3) || ((o.alloc0_idx != o.ret_idx) && (o.alloc1_idx != o.ret_idx))) := by
  intro hinv hocc
  cases s; cases i
  dsimp only [robInv, stepOut, comb] at hinv hocc ⊢
  bv_decide

/-- 2. Branch-checkpoint rollback kills all speculative entries masked by ckpt_mask & blocks commit. -/
theorem ooorob_rtl_ckpt_flush_kills_speculative (s : State) (i : Input) :
    i.rst_n == 1#1 -> i.ckpt_flush == 1#1 ->
    let o := stepOut s i
    let s' := stepState s i
    ((s'.st_valid_r &&& i.ckpt_mask) == 0#4) &&
    ((s'.st_done_r  &&& i.ckpt_mask) == 0#4) &&
    (o.ret_fire == 0#1) &&
    (s'.st_commit_cnt_r == s.st_commit_cnt_r) := by
  intro hrst hfl
  cases s; cases i
  dsimp only [stepOut, stepState, comb, next] at hrst hfl ⊢
  bv_decide

/-- 3. Stage-C1 ret_clear_mask_r guard prevents double-retirement of a freshly retiring slot. -/
theorem ooorob_rtl_no_double_retire (s : State) (i : Input) :
    ((s.st_ret_clear_mask_r >>> (BitVec.zeroExtend 4 s.st_head_r)) &&& 1#4) == 1#4 ->
    (stepOut s i).ret_fire == 0#1 := by
  intro hclr
  cases s; cases i
  simp only [stepOut, comb] at hclr ⊢
  bv_decide

/-- 4. Single-step architectural refinement (out-of-order wb -> strict in-order head commit). -/
theorem ooorob_rtl_step_fire (s : State) (i : Input) :
    i.rst_n == 1#1 -> ((stepOut s i).ret_fire == 1#1) = true ->
    (stepState s i).st_commit_cnt_r = s.st_commit_cnt_r + 1#8 ∧
    (stepState s i).st_last_commit_r = (stepOut s i).ret_tag := by
  intro hrst hfire
  constructor
  · cases s; cases i
    simp only [stepOut, stepState, comb, next] at hrst hfire ⊢
    bv_decide
  · cases s; cases i
    simp only [stepOut, stepState, comb, next] at hrst hfire ⊢
    bv_decide

theorem ooorob_rtl_step_idle (s : State) (i : Input) :
    i.rst_n == 1#1 -> ((stepOut s i).ret_fire == 1#1) = false ->
    (stepState s i).st_commit_cnt_r = s.st_commit_cnt_r ∧
    (stepState s i).st_last_commit_r = s.st_last_commit_r := by
  intro hrst hidle
  constructor
  · cases s; cases i
    simp only [stepOut, stepState, comb, next] at hrst hidle ⊢
    bv_decide
  · cases s; cases i
    simp only [stepOut, stepState, comb, next] at hrst hidle ⊢
    bv_decide

theorem ooorob_rtl_step_refines (s : State) (i : Input) (hrst : i.rst_n == 1#1) :
    projArch (stepState s i) =
      match commitEv s i with
      | none     => projArch s
      | some tag => { commitCnt := (projArch s).commitCnt + 1#8, lastCommit := tag } := by
  unfold commitEv
  dsimp only
  cases hfire : ((stepOut s i).ret_fire == 1#1)
  · simp only [Bool.false_eq_true, ↓reduceIte]
    have ⟨h1, h2⟩ := ooorob_rtl_step_idle s i hrst hfire
    exact arch_eq h1 h2
  · simp only [↓reduceIte]
    have ⟨h1, h2⟩ := ooorob_rtl_step_fire s i hrst hfire
    exact arch_eq h1 h2

/-- 5. Unbounded trace refinement via OxrLean.OooRob.ooorob_unbounded_inorder_refines. -/
abbrev ActiveInput := { i : Input // i.rst_n == 1#1 }

def oooRobRefines : OooRobRefines State ActiveInput := {
  step     := fun s ai => stepState s ai.1
  projArch := projArch
  commitEv := fun s ai => commitEv s ai.1
  inv      := fun _ => True
  invPres  := fun _ _ _ => trivial
  stepRef  := fun s ai _ => ooorob_rtl_step_refines s ai.1 ai.2
}

theorem ooorob_unbounded_trace_refines (s0 : State) (tr : List ActiveInput) :
    projArch (runRob oooRobRefines.step s0 tr) =
      runRobArch (projArch s0) (collectCommits oooRobRefines.step oooRobRefines.commitEv s0 tr) :=
  ooorob_unbounded_inorder_refines oooRobRefines s0 tr trivial

end OxrLean.OooRobProof
"""


def _build_rob_proof(sv_path: pathlib.Path, work_dir: pathlib.Path) -> tuple[bool, str, float]:
    mod = lift_verilog_to_tickir(sv_path, top="OooDualBankRob")
    eq = verify_tickir_roundtrip_equiv(sv_path, top="OooDualBankRob")
    assert eq["z3_miter"]["ok"] and eq["z3_miter"]["result"] == "unsat", f"XR-FORMAL-003 z3 miter failed: {eq}"

    lproj = work_dir / "lean_proj"
    emit_lean4_bundle(mod, lproj)
    proof_file = lproj / "OxrLean" / "OooRobProof.lean"
    proof_file.write_text(PROOF_LEAN, encoding="utf-8", newline="\n")
    root_lib = lproj / "OxrLean.lean"
    root_lib.write_text(root_lib.read_text(encoding="utf-8") + "import OxrLean.OooRobProof\n", encoding="utf-8", newline="\n")

    for lf in sorted((lproj / "OxrLean").glob("*.lean")):
        txt = lf.read_text(encoding="utf-8")
        assert "sorry" not in txt and "axiom " not in txt, f"Forbidden sorry/axiom in {lf.name}"

    lake = find_lake()
    assert lake, "lake not found"
    t0 = time.perf_counter()
    proc = subprocess.run([lake, "build", "OxrLean.OooRobProof"], cwd=lproj, text=True, capture_output=True, timeout=180)
    elapsed = round(time.perf_counter() - t0, 2)
    return proc.returncode == 0, (proc.stdout + "\n" + proc.stderr)[-600:], elapsed


def main() -> int:
    # Verilator -Wall lint gate
    ver = subprocess.run(
        ["verilator", "--lint-only", "-Wall", str(ROB_SV)],
        text=True, capture_output=True, check=False,
    )
    assert ver.returncode == 0, f"verilator -Wall failed: {ver.stdout}\n{ver.stderr}"

    gold_src = ROB_SV.read_text(encoding="utf-8")

    # 1. Golden zero-shadow proof
    with tempfile.TemporaryDirectory(prefix="oxr_ooorob_gold_") as td:
        w = pathlib.Path(td)
        ok, log, elapsed = _build_rob_proof(ROB_SV, w)
        if not ok:
            print(f"[ooorob_lean4] GOLDEN FAILED ({elapsed}s):\n{log}", file=sys.stderr)
            return 1
        print(f"[ooorob_lean4] golden proof PASS ({elapsed}s, 0 sorry / 0 axiom, XR-FORMAL-003 equiv=ok)", flush=True)

    # 2. Three real RTL mutations on OooDualBankRob.sv (must ALL be rejected by Lean 4 kernel!)
    mutants = [
        (
            "bank_parity_collision",
            "wire [1:0] a1_idx = tail_r + 2'd1;",
            "wire [1:0] a1_idx = tail_r;",
        ),
        (
            "double_retire_missing_clr_guard",
            "wire do_retire  = !ckpt_flush && head_valid && head_done && !head_clr && (occ_r != 3'd0);",
            "wire do_retire  = !ckpt_flush && head_valid && head_done && (occ_r != 3'd0);",
        ),
        (
            "ckpt_flush_speculative_leak",
            "valid_r          <= valid_r & (~ckpt_mask);",
            "valid_r          <= valid_r | ckpt_mask;",
        ),
    ]
    killed = 0
    for mname, old, new in mutants:
        assert old in gold_src, f"Mutant anchor not found: {old}"
        with tempfile.TemporaryDirectory(prefix=f"oxr_ooorob_mut_{mname}_") as td:
            w = pathlib.Path(td)
            mut_sv = w / "OooDualBankRob.sv"
            mut_sv.write_text(gold_src.replace(old, new, 1), encoding="utf-8", newline="\n")
            ok, _, elapsed = _build_rob_proof(mut_sv, w)
            assert not ok, f"Mutant {mname} survived Lean 4 kernel!"
            killed += 1
            print(f"[ooorob_lean4] mutant KILLED: {mname} ({elapsed}s)", flush=True)

    assert killed == len(mutants)
    print(f"[ooorob_lean4] ZERO_SHADOW_OOOROB_DUALBANK_REFINEMENT_PASS (mutants_killed={killed}/{len(mutants)})", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
