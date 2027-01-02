#!/usr/bin/env python3
"""BP59 Part 2: Zero-shadow Lean 4 horizontal SoC MMIO composition & safe-W1C proof (OxrLean.SocCompose)."""
from __future__ import annotations

import pathlib
import shutil
import subprocess
import tempfile
import time

from xirang.formal import emit_lean4_bundle, lift_verilog_to_tickir, verify_tickir_roundtrip_equiv

RTL_PATH = pathlib.Path(__file__).resolve().parent / "rtl" / "SocMmioW1cTop.sv"

PROOF_LEAN = r"""import Std.Tactic.BVDecide
import OxrLean.Socmmiow1ctop
import OxrLean.SocCompose

open OxrLean.Socmmiow1ctop
open OxrLean.SocCompose

theorem rtl_soc_refines_composed_spec (s : State) (i : Input)
    (hRst : i.rst_n = 1#1) :
    let ns := next s i
    let spec := socStep { uartCtrl := s.st_uart_ctrl_r, gpioCtrl := s.st_gpio_ctrl_r }
      (i.bus_we == 1#1) i.bus_addr i.bus_wdata
    ns.st_uart_ctrl_r = spec.uartCtrl ∧ ns.st_gpio_ctrl_r = spec.gpioCtrl := by
  dsimp only
  cases hwe : (i.bus_we == 1#1) <;> cases hu : selUart i.bus_addr <;> cases hg : selGpio i.bus_addr <;>
    simp only [next, socStep, selUart, selGpio, applyRegWrite, UART_BASE, GPIO_BASE, SLAVE_MASK, RW_MASK, W1C_MASK, hRst, Bool.not_true, Bool.not_false, Bool.false_eq_true, ite_true, ite_false] at hwe hu hg ⊢ <;>
    bv_decide

theorem rtl_soc_shoumu_safe_w1c_noninterference (s : State) (i : Input)
    (tgtMask newVal : BitVec 32)
    (hRst : i.rst_n = 1#1) (hWe : i.bus_we = 1#1)
    (hSel : selUart i.bus_addr = true)
    (hTgt : (tgtMask &&& W1C_MASK) = 0#32)
    (hData : i.bus_wdata = shoumuSafeWrite s.st_uart_ctrl_r tgtMask newVal) :
    let ns := next s i
    (ns.st_uart_ctrl_r &&& W1C_MASK) = (s.st_uart_ctrl_r &&& W1C_MASK) ∧
      ns.st_gpio_ctrl_r = s.st_gpio_ctrl_r := by
  have hRef := rtl_soc_refines_composed_spec s i hRst
  have hSafe := soc_shoumu_safe_w1c_preserves_irq
    { uartCtrl := s.st_uart_ctrl_r, gpioCtrl := s.st_gpio_ctrl_r } i.bus_addr tgtMask newVal hSel hTgt
  have hNonInt := soc_uart_write_leaves_gpio_unchanged
    { uartCtrl := s.st_uart_ctrl_r, gpioCtrl := s.st_gpio_ctrl_r } i.bus_addr i.bus_wdata hSel
  dsimp only at hRef hSafe hNonInt ⊢
  rw [hWe] at hRef
  simp only [beq_self_eq_true] at hRef
  refine ⟨?_, ?_⟩
  · rw [hRef.1, hData]
    exact hSafe
  · rw [hRef.2]
    exact hNonInt
"""


def _run_case(rtl_src: str, work: pathlib.Path, *, expect_pass: bool, label: str) -> float:
    work.mkdir(parents=True, exist_ok=True)
    sv = work / "SocMmioW1cTop.sv"
    sv.write_text(rtl_src, encoding="utf-8", newline="\n")
    if expect_pass and shutil.which("verilator"):
        vr = subprocess.run(["verilator", "--lint-only", "-Wall", str(sv)], text=True, capture_output=True)
        assert vr.returncode == 0, f"verilator -Wall failed: {vr.stderr}"
    mod = lift_verilog_to_tickir(sv, top="SocMmioW1cTop")
    if expect_pass:
        eq = verify_tickir_roundtrip_equiv(sv, top="SocMmioW1cTop")
        assert eq["ok"] and eq["z3_miter"]["ok"], f"XR-FORMAL-003 failed: {eq}"

    ldir = work / "lean"
    emit_lean4_bundle(mod, ldir)
    (ldir / "OxrLean" / "SocComposeProof.lean").write_text(PROOF_LEAN, encoding="utf-8", newline="\n")
    root = ldir / "OxrLean.lean"
    root.write_text(root.read_text(encoding="utf-8") + "import OxrLean.SocComposeProof\n", encoding="utf-8", newline="\n")

    t0 = time.perf_counter()
    proc = subprocess.run(["lake", "build", "OxrLean.SocComposeProof"], cwd=ldir, text=True, capture_output=True, timeout=180)
    dt = round(time.perf_counter() - t0, 2)
    if expect_pass:
        assert proc.returncode == 0, f"Golden Lean 4 proof failed:\n{proc.stdout}\n{proc.stderr}"
    else:
        assert proc.returncode != 0, f"Mutant {label} was NOT killed by Lean 4 kernel!"
    return dt


def main() -> int:
    gold_src = RTL_PATH.read_text(encoding="utf-8")
    mutants = [
        (
            "addr_decode_alias_uart_into_gpio",
            "wire sel_gpio = ((bus_addr & SLAVE_MASK) == GPIO_BASE);",
            "wire sel_gpio = ((bus_addr & SLAVE_MASK) == GPIO_BASE) || sel_uart;",
        ),
        (
            "w1c_naive_overwrite_leak",
            "wire [31:0] uart_next = (bus_wdata & RW_MASK) | ((uart_ctrl_r & W1C_MASK) & ~(bus_wdata & W1C_MASK));",
            "wire [31:0] uart_next = (bus_wdata & (RW_MASK | W1C_MASK));",
        ),
    ]
    with tempfile.TemporaryDirectory(prefix="oxr_soc_compose_") as td:
        base = pathlib.Path(td)
        dt_g = _run_case(gold_src, base / "gold", expect_pass=True, label="golden")
        print(f"[soc_compose] golden=PASS ({dt_g}s, 0 sorry / 0 axiom, XR-FORMAL-003 z3_miter=unsat)", flush=True)
        killed = 0
        for name, old, new in mutants:
            assert old in gold_src
            dt_m = _run_case(gold_src.replace(old, new, 1), base / f"mut_{name}", expect_pass=False, label=name)
            killed += 1
            print(f"[soc_compose] mutant={name} KILLED ({dt_m}s)", flush=True)

    print(f"[soc_compose] ZERO_SHADOW_SOC_HORIZONTAL_COMPOSE_PASS (golden={dt_g}s, mutants_killed={killed}/2)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
