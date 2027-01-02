#!/usr/bin/env python3
"""BP56: Zero-shadow Lean 4 kernel refinement for ipcoh/packages/cohdir (4-set x 4-sharer MESI)."""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

from xirang.formal import emit_lean4_bundle, lift_verilog_to_tickir, verify_tickir_roundtrip_equiv
from xirang.formal.lean4 import find_lake

VERIFY_ROOT = pathlib.Path(__file__).resolve().parent.parent
REPOS_ROOT = pathlib.Path(os.environ.get("OXR_REPOS", str(pathlib.Path.home() / "xr" / "repos")))

PROOF_LEAN = r"""import OxrLean.Mkcohdirformaltop
import OxrLean.CohDir
import Std.Tactic.BVDecide

namespace OxrLean.CohDirProof

open OxrLean.Mkcohdirformaltop
open OxrLean.CohDir

set_option maxHeartbeats 2000000

def projSet0 (s : State) : DirLine := { st := s.st_dir_states_0, sharers := s.st_dir_masks_0 }
def projSet1 (s : State) : DirLine := { st := s.st_dir_states_1, sharers := s.st_dir_masks_1 }
def projSet2 (s : State) : DirLine := { st := s.st_dir_states_2, sharers := s.st_dir_masks_2 }
def projSet3 (s : State) : DirLine := { st := s.st_dir_states_3, sharers := s.st_dir_masks_3 }

def swmrAll (s : State) : Bool :=
  swmrPred (projSet0 s) && swmrPred (projSet1 s) && swmrPred (projSet2 s) && swmrPred (projSet3 s)

def validStepIn (i : Input) : Bool :=
  (i.RST_N == 1#1) && (i.access_op != 3#2)

def stepState (s : State) (i : Input) : State := next s i
def stepOut   (s : State) (i : Input) : Output := comb s i

def reqForSet (idx : BitVec 2) (i : Input) : Option DirReq :=
  if (i.EN_access == 1#1) && (i.access_setIdx == idx) then
    some { op := i.access_op, sharer := i.access_sharerId }
  else
    none

private theorem set_eq {a b : DirLine} (h1 : a.st = b.st) (h2 : a.sharers = b.sharers) : a = b := by
  cases a; cases b; simp_all

/-- Per-set zero-shadow refinement against OxrLean.CohDir.atomicNext (Sets 0..3). -/
theorem cohdir_rtl_refines_set0 (s : State) (i : Input) (hi : validStepIn i = true) :
    projSet0 (stepState s i) =
      match reqForSet 0#2 i with | none => projSet0 s | some r => atomicNext (projSet0 s) r := by
  unfold reqForSet
  cases hhit : ((i.EN_access == 1#1) && (i.access_setIdx == 0#2))
  · simp only [Bool.false_eq_true, ↓reduceIte]
    apply set_eq
    · cases s; cases i; simp only [validStepIn, projSet0, stepState, next] at hi hhit ⊢; bv_decide
    · cases s; cases i; simp only [validStepIn, projSet0, stepState, next] at hi hhit ⊢; bv_decide
  · simp only [↓reduceIte]
    apply set_eq
    · cases s; cases i; simp only [validStepIn, projSet0, stepState, next, atomicNext, atomicDirStep, sharerMask] at hi hhit ⊢; bv_decide
    · cases s; cases i; simp only [validStepIn, projSet0, stepState, next, atomicNext, atomicDirStep, sharerMask] at hi hhit ⊢; bv_decide

theorem cohdir_rtl_refines_set1 (s : State) (i : Input) (hi : validStepIn i = true) :
    projSet1 (stepState s i) =
      match reqForSet 1#2 i with | none => projSet1 s | some r => atomicNext (projSet1 s) r := by
  unfold reqForSet
  cases hhit : ((i.EN_access == 1#1) && (i.access_setIdx == 1#2))
  · simp only [Bool.false_eq_true, ↓reduceIte]
    apply set_eq
    · cases s; cases i; simp only [validStepIn, projSet1, stepState, next] at hi hhit ⊢; bv_decide
    · cases s; cases i; simp only [validStepIn, projSet1, stepState, next] at hi hhit ⊢; bv_decide
  · simp only [↓reduceIte]
    apply set_eq
    · cases s; cases i; simp only [validStepIn, projSet1, stepState, next, atomicNext, atomicDirStep, sharerMask] at hi hhit ⊢; bv_decide
    · cases s; cases i; simp only [validStepIn, projSet1, stepState, next, atomicNext, atomicDirStep, sharerMask] at hi hhit ⊢; bv_decide

theorem cohdir_rtl_refines_set2 (s : State) (i : Input) (hi : validStepIn i = true) :
    projSet2 (stepState s i) =
      match reqForSet 2#2 i with | none => projSet2 s | some r => atomicNext (projSet2 s) r := by
  unfold reqForSet
  cases hhit : ((i.EN_access == 1#1) && (i.access_setIdx == 2#2))
  · simp only [Bool.false_eq_true, ↓reduceIte]
    apply set_eq
    · cases s; cases i; simp only [validStepIn, projSet2, stepState, next] at hi hhit ⊢; bv_decide
    · cases s; cases i; simp only [validStepIn, projSet2, stepState, next] at hi hhit ⊢; bv_decide
  · simp only [↓reduceIte]
    apply set_eq
    · cases s; cases i; simp only [validStepIn, projSet2, stepState, next, atomicNext, atomicDirStep, sharerMask] at hi hhit ⊢; bv_decide
    · cases s; cases i; simp only [validStepIn, projSet2, stepState, next, atomicNext, atomicDirStep, sharerMask] at hi hhit ⊢; bv_decide

theorem cohdir_rtl_refines_set3 (s : State) (i : Input) (hi : validStepIn i = true) :
    projSet3 (stepState s i) =
      match reqForSet 3#2 i with | none => projSet3 s | some r => atomicNext (projSet3 s) r := by
  unfold reqForSet
  cases hhit : ((i.EN_access == 1#1) && (i.access_setIdx == 3#2))
  · simp only [Bool.false_eq_true, ↓reduceIte]
    apply set_eq
    · cases s; cases i; simp only [validStepIn, projSet3, stepState, next] at hi hhit ⊢; bv_decide
    · cases s; cases i; simp only [validStepIn, projSet3, stepState, next] at hi hhit ⊢; bv_decide
  · simp only [↓reduceIte]
    apply set_eq
    · cases s; cases i; simp only [validStepIn, projSet3, stepState, next, atomicNext, atomicDirStep, sharerMask] at hi hhit ⊢; bv_decide
    · cases s; cases i; simp only [validStepIn, projSet3, stepState, next, atomicNext, atomicDirStep, sharerMask] at hi hhit ⊢; bv_decide

private theorem swmr_step_of_ref {d d' : DirLine} {o : Option DirReq}
    (hd : swmrPred d = true)
    (hr : d' = match o with | none => d | some r => atomicNext d r) :
    swmrPred d' = true := by
  subst hr
  cases o with
  | none => exact hd
  | some r => exact atomicDirStep_preserves_swmr d r hd

/-- Compositional 4-set x 4-sharer SWMR invariance deduced directly from per-set lifted RTL refinement. -/
theorem cohdir_rtl_swmr_preserved (s : State) (i : Input)
    (hi : validStepIn i = true) (hsw : swmrAll s = true) :
    swmrAll (stepState s i) = true := by
  unfold swmrAll at hsw ⊢
  simp only [Bool.and_eq_true] at hsw ⊢
  exact ⟨⟨⟨swmr_step_of_ref hsw.1.1.1 (cohdir_rtl_refines_set0 s i hi),
           swmr_step_of_ref hsw.1.1.2 (cohdir_rtl_refines_set1 s i hi)⟩,
          swmr_step_of_ref hsw.1.2 (cohdir_rtl_refines_set2 s i hi)⟩,
         swmr_step_of_ref hsw.2 (cohdir_rtl_refines_set3 s i hi)⟩

/-- Exact snoop probeMask and grantMod bit-packed response on lifted RTL output `access` (11-bit). -/
theorem cohdir_rtl_probe_mask_matches_spec (s : State) (i : Input) :
    validStepIn i = true -> i.EN_access == 1#1 -> i.access_setIdx == 0#2 ->
    let o := stepOut s i
    let gold := atomicDirStep (projSet0 s) { op := i.access_op, sharer := i.access_sharerId }
    (BitVec.extractLsb' 1 4 o.access == gold.probeMsk) &&
    (BitVec.extractLsb' 0 1 o.access == gold.grantMod) := by
  intro hi hen hidx
  cases s; cases i
  dsimp only [validStepIn, stepOut, comb, projSet0, atomicDirStep, sharerMask] at hi hen hidx ⊢
  bv_decide

/-- Unbounded multi-cycle compositional refinement via OxrLean.CohDir.cohdir_unbounded_refines. -/
abbrev ValidInput := { i : Input // validStepIn i = true }

def cohDirRefinesSet0 : CohDirRefines State ValidInput := {
  step    := fun s vi => stepState s vi.1
  proj    := projSet0
  reqOf   := fun vi => reqForSet 0#2 vi.1
  inv     := fun s => swmrAll s = true
  invPres := fun s vi h => cohdir_rtl_swmr_preserved s vi.1 vi.2 h
  stepRef := fun s vi _ => cohdir_rtl_refines_set0 s vi.1 vi.2
}

theorem cohdir_unbounded_trace_refines_and_swmr (s0 : State) (tr : List ValidInput)
    (h0 : swmrAll s0 = true) :
    projSet0 (runDir cohDirRefinesSet0.step s0 tr) =
      runAtomicDir (projSet0 s0) (tr.map cohDirRefinesSet0.reqOf) :=
  cohdir_unbounded_refines cohDirRefinesSet0 s0 tr h0

end OxrLean.CohDirProof
"""


def _compile_cohdir(work_dir: pathlib.Path, cohfsm_override: str | None = None) -> pathlib.Path:
    coh_pkg = REPOS_ROOT / "ipcoh" / "packages" / "cohdir"
    xrabi_hw = REPOS_ROOT / "xrabi" / "hwsrc"
    src_copy = work_dir / "src"
    src_copy.mkdir(parents=True, exist_ok=True)
    for f in (coh_pkg / "hwsrc").glob("*"):
        if f.is_file():
            shutil.copy2(f, src_copy / f.name)
    for f in (coh_pkg / "formal").glob("*.bsv"):
        shutil.copy2(f, src_copy / f.name)
    if cohfsm_override is not None:
        (src_copy / "CohFsm.bs").write_text(cohfsm_override, encoding="utf-8", newline="\n")

    vdir = work_dir / "v"
    bdir = work_dir / "b"
    vdir.mkdir(exist_ok=True)
    bdir.mkdir(exist_ok=True)
    bpath = f"{src_copy}:{xrabi_hw}:+"
    cmd = [
        "bsc", "-verilog", "-vdir", str(vdir), "-bdir", str(bdir),
        "-p", bpath, "-g", "mkCohdirFormalTop", "-u", str(src_copy / "CohdirFormalTop.bsv"),
    ]
    res = subprocess.run(cmd, text=True, capture_output=True, check=False, timeout=120)
    if res.returncode != 0:
        raise RuntimeError(f"bsc failed: {res.stdout}\n{res.stderr}")
    vfile = vdir / "mkCohdirFormalTop.v"
    assert vfile.is_file(), f"missing {vfile}"
    return vfile


def _build_proof(vfile: pathlib.Path, work_dir: pathlib.Path) -> tuple[bool, str, float]:
    mod = lift_verilog_to_tickir(vfile, top="mkCohdirFormalTop")
    eq = verify_tickir_roundtrip_equiv(vfile, top="mkCohdirFormalTop")
    assert eq["ok"], f"XR-FORMAL-003 roundtrip equiv failed: {eq}"

    lproj = work_dir / "lean_proj"
    emit_lean4_bundle(mod, lproj)
    proof_file = lproj / "OxrLean" / "CohDirProof.lean"
    proof_file.write_text(PROOF_LEAN, encoding="utf-8", newline="\n")
    root_lib = lproj / "OxrLean.lean"
    root_lib.write_text(root_lib.read_text(encoding="utf-8") + "import OxrLean.CohDirProof\n", encoding="utf-8", newline="\n")

    for lf in sorted((lproj / "OxrLean").glob("*.lean")):
        txt = lf.read_text(encoding="utf-8")
        assert "sorry" not in txt and "axiom " not in txt, f"Forbidden sorry/axiom in {lf.name}"

    lake = find_lake()
    assert lake, "lake not found"
    t0 = time.perf_counter()
    proc = subprocess.run([lake, "build", "OxrLean.CohDirProof"], cwd=lproj, text=True, capture_output=True, timeout=180)
    elapsed = round(time.perf_counter() - t0, 2)
    return proc.returncode == 0, (proc.stdout + "\n" + proc.stderr)[-600:], elapsed


def main() -> int:
    coh_fsm = (REPOS_ROOT / "ipcoh" / "packages" / "cohdir" / "hwsrc" / "CohFsm.bs").read_text(encoding="utf-8")

    # 1. Golden zero-shadow proof
    with tempfile.TemporaryDirectory(prefix="oxr_cohdir_gold_") as td:
        w = pathlib.Path(td)
        vfile = _compile_cohdir(w)
        ok, log, elapsed = _build_proof(vfile, w)
        if not ok:
            print(f"[cohdir_lean4] GOLDEN FAILED ({elapsed}s):\n{log}", file=sys.stderr)
            return 1
        print(f"[cohdir_lean4] golden proof PASS ({elapsed}s, 0 sorry / 0 axiom, XR-FORMAL-003 equiv=ok)", flush=True)

    # 2. Three real RTL mutations on CohFsm.bs (must ALL be rejected by Lean 4 kernel!)
    mutants = [
        (
            "drop_shared_probe_mask",
            "let pm = if st == DirModified then (curSh & invert reqMask) else 0",
            "let pm = 0",
        ),
        (
            "excl_violates_swmr",
            "nextSharers = reqMask;",
            "nextSharers = curSh | reqMask;",
        ),
        (
            "release_empty_stays_shared",
            "nextState   = if ns == 0 then DirInvalid else DirShared;",
            "nextState   = DirShared;",
        ),
    ]
    killed = 0
    for mname, old, new in mutants:
        assert old in coh_fsm, f"Mutant anchor not found in CohFsm.bs: {old}"
        mut_src = coh_fsm.replace(old, new, 1)
        with tempfile.TemporaryDirectory(prefix=f"oxr_cohdir_mut_{mname}_") as td:
            w = pathlib.Path(td)
            vfile = _compile_cohdir(w, cohfsm_override=mut_src)
            ok, _, elapsed = _build_proof(vfile, w)
            assert not ok, f"Mutant {mname} survived Lean 4 kernel!"
            killed += 1
            print(f"[cohdir_lean4] mutant KILLED: {mname} ({elapsed}s)", flush=True)

    assert killed == len(mutants)
    print(f"[cohdir_lean4] ZERO_SHADOW_COHDIR_MESI_REFINEMENT_PASS (mutants_killed={killed}/{len(mutants)})", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
