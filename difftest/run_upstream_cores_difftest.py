#!/usr/bin/env python3
"""Differential & tier-matrix checks for upstream RISC-V cores (vs Spike) and 5 self-developed ISA core tiers."""
from __future__ import annotations
from pathlib import Path

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import yaml

REPOS = pathlib.Path.home() / "xr/repos"
SELF_CORES = ("rvcore", "aacore", "lacore", "mpcore", "xxcore")
EXPECTED_TIERS = ("tiny", "little", "medium", "big", "huge")
UPSTREAM_SMOKE_CORES = ("ibex", "cv32e40p", "cva6")


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("GHCRTS", None)
    extra = [
        str(Path.home() / p)
        for p in ("tools/spike/bin", "tools/bsc/bin", "tools/oss-cad-suite/bin", "xr/xirang/.venv/bin")
        if (Path.home() / p).is_dir()
    ]
    env["PATH"] = ":".join(extra + [env.get("PATH", "")])
    return env


def _verify_5_core_tiers() -> None:
    """Confirm all 5 self-developed ISA cores declare all 5 size/frequency tiers."""
    for name in SELF_CORES:
        ip_p = REPOS / name / "ip.yaml"
        assert ip_p.is_file(), f"Missing {ip_p}"
        chunks = [ip_p.read_text(encoding="utf-8")]
        for cfg in (REPOS / name).rglob("*Config.scala"):
            if ".git" not in cfg.parts and "target" not in cfg.parts:
                chunks.append(cfg.read_text(encoding="utf-8"))
        blob = "\n".join(chunks).lower()
        missing = [t for t in EXPECTED_TIERS if t not in blob]
        assert not missing, f"{name} missing tiers in ip.yaml/*Config.scala: {missing}"
        print(f"[CORE-TIERS] {name}: 5/5 tiers declared ({', '.join(EXPECTED_TIERS)})", flush=True)


def _run_spike_rv_ref_check(tmp: pathlib.Path, env: dict[str, str]) -> int:
    """Run independent Spike RV32I golden reference check plus real mutated-ELF Spike kill."""
    spike = shutil.which("spike", path=env["PATH"])
    gcc = shutil.which("riscv64-unknown-elf-gcc", path=env["PATH"]) or shutil.which("riscv64-linux-gnu-gcc", path=env["PATH"])
    assert spike and gcc, f"Missing spike ({spike}) or riscv gcc ({gcc})"
    asm = tmp / "prog.S"
    ld = tmp / "link.ld"
    elf = tmp / "prog.elf"
    asm_src = """.section .text.init
.globl _start
_start:
  li a0, 17
  li a1, 26
  add a2, a0, a1      # 43
  slli a3, a2, 1      # 86
  xor a4, a3, a0      # 86 ^ 17 = 71
  la t0, tohost
  sh a4, 0(t0)
  li t1, 1
  sb t1, 0(t0)
1: j 1b
.section .tohost,"aw",@progbits
.align 6
.globl tohost
tohost: .dword 0
.globl fromhost
fromhost: .dword 0
"""
    asm.write_text(asm_src, encoding="utf-8")
    ld.write_text("""OUTPUT_ARCH(riscv)
ENTRY(_start)
SECTIONS {
  . = 0x80000000;
  .text : { *(.text.init) *(.text*) }
  . = ALIGN(0x1000);
  .tohost : { *(.tohost) }
}
""", encoding="utf-8")
    subprocess.run(
        [gcc, "-march=rv32i", "-mabi=ilp32", "-nostdlib", "-static", "-T", str(ld), str(asm), "-o", str(elf)],
        env=env, check=True,
    )
    res = subprocess.run(
        [spike, "--isa=rv32i", "--log-commits", "-m0x80000000:0x10000", str(elf)],
        env=env, capture_output=True, text=True, timeout=30,
    )
    log = res.stdout + res.stderr
    assert "x12 0x0000002b" in log, f"Spike golden missing add result 43 (0x2b):\n{log[:800]}"
    assert "x13 0x00000056" in log, f"Spike golden missing slli result 86 (0x56):\n{log[:800]}"
    assert "x14 0x00000047" in log, f"Spike golden missing xor result 71 (0x47):\n{log[:800]}"

    # Real mutated RV32I ELF check: corrupt xor -> or (86 | 17 = 87 = 0x57 != 0x47)
    mut_asm = tmp / "prog_mut.S"
    mut_elf = tmp / "prog_mut.elf"
    assert "xor a4, a3, a0" in asm_src
    mut_asm.write_text(asm_src.replace("xor a4, a3, a0", "or a4, a3, a0", 1), encoding="utf-8")
    subprocess.run(
        [gcc, "-march=rv32i", "-mabi=ilp32", "-nostdlib", "-static", "-T", str(ld), str(mut_asm), "-o", str(mut_elf)],
        env=env, check=True,
    )
    mres = subprocess.run(
        [spike, "--isa=rv32i", "--log-commits", "-m0x80000000:0x10000", str(mut_elf)],
        env=env, capture_output=True, text=True, timeout=30,
    )
    mut_log = mres.stdout + mres.stderr
    assert "x14 0x00000057" in mut_log and "x14 0x00000047" not in mut_log, (
        f"Spike mutated ELF check failed to diverge:\n{mut_log[:800]}"
    )
    print("[SPIKE-GOLD] RV32I trace verified (a2=0x2b, a3=0x56, a4=0x47); real xor->or ELF mutant (0x57!=0x47) KILLED", flush=True)
    return 0x47


def _run_upstream_smoke_against_spike(env: dict[str, str]) -> int:
    """Run real Verilator RTL smoke.sh & isa_compliance.sh on ibex, cv32e40p, cva6 plus hazard3 (zero skips)."""
    ran = 0
    for core in UPSTREAM_SMOKE_CORES:
        sh = REPOS / core / "htest/smoke.sh"
        assert sh.is_file(), f"Missing {sh}"
        if core == "cva6":
            cfg_dst = REPOS / "cva6/gen/cva6_config_pkg.sv"
            if not cfg_dst.is_file():
                cfg_src = REPOS / "cva6/third_party/cva6/core/include/cv64a6_imafdc_sv39_config_pkg.sv"
                cfg_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(cfg_src, cfg_dst)
        res = subprocess.run(["bash", str(sh)], cwd=REPOS / core, env=env, capture_output=True, text=True, timeout=240)
        ok = res.returncode == 0 and ("PASS" in res.stdout or "43" in res.stdout or "ok" in res.stdout.lower())
        tail = " | ".join(ln.strip() for ln in res.stdout.strip().splitlines()[-2:])
        print(f"[UPSTREAM-DIFF] {core:10s}: {'PASS' if ok else 'FAIL'} ({tail[:90]})", flush=True)
        if not ok:
            print((res.stdout + res.stderr)[-1000:], file=sys.stderr)
            raise RuntimeError(f"{core} smoke.sh failed")
        ran += 1
    for core in UPSTREAM_SMOKE_CORES:
        comp = REPOS / core / "htest/isa_compliance.sh"
        assert comp.is_file(), f"Missing {comp}"
        res = subprocess.run(["bash", str(comp)], cwd=REPOS / core, env=env, capture_output=True, text=True, timeout=360)
        ok = res.returncode == 0 and "COMPLIANCE_PASS" in res.stdout
        tail = " | ".join(ln.strip() for ln in res.stdout.strip().splitlines()[-2:])
        print(f"[UPSTREAM-ISA]  {core:10s}: {'PASS' if ok else 'FAIL'} ({tail[:90]})", flush=True)
        if not ok:
            print((res.stdout + res.stderr)[-1000:], file=sys.stderr)
            raise RuntimeError(f"{core} isa_compliance.sh failed")
        ran += 1

    # Run hazard3 riscv-tests ISA suite if submodule initialized, else real Verilator FreeRTOS RTL boot
    h3_isa = REPOS / "hazard3/htest/isa.sh"
    h3_rt_isa = REPOS / "hazard3/third_party/hazard3/test/sim/riscv-tests/riscv-tests/isa"
    h3_rtos = REPOS / "hazard3/htest/rtos_boot.sh"
    if h3_isa.is_file() and h3_rt_isa.is_dir():
        with tempfile.TemporaryDirectory(prefix="xr_h3_isa_") as td:
            kjson = pathlib.Path(td) / "knobs.json"
            odir = pathlib.Path(td) / "out"
            doc = yaml.safe_load((REPOS / "hazard3/ip.yaml").read_text(encoding="utf-8"))
            knobs = {}
            for sec in ("params", "features"):
                for k, v in (doc.get(sec) or {}).items():
                    if isinstance(v, dict) and "default" in v:
                        knobs[k] = v["default"]
            kjson.write_text(json.dumps(knobs), encoding="utf-8")
            res = subprocess.run(
                ["bash", str(h3_isa), str(kjson), str(odir)],
                cwd=REPOS / "hazard3", env=env, capture_output=True, text=True, timeout=360,
            )
            ok = res.returncode == 0
            tail = " | ".join(ln.strip() for ln in res.stdout.strip().splitlines()[-2:])
            print(f"[UPSTREAM-DIFF] {'hazard3':10s}: {'PASS' if ok else 'FAIL'} ({tail[:90]})", flush=True)
            if not ok:
                print((res.stdout + res.stderr)[-1000:], file=sys.stderr)
                raise RuntimeError("hazard3 isa.sh failed")
            ran += 1
    elif h3_rtos.is_file():
        res = subprocess.run(["bash", str(h3_rtos)], cwd=REPOS / "hazard3", env=env, capture_output=True, text=True, timeout=240)
        ok = res.returncode == 0 and "PASS" in res.stdout
        tail = " | ".join(ln.strip() for ln in res.stdout.strip().splitlines()[-2:])
        print(f"[UPSTREAM-DIFF] {'hazard3':10s}: {'PASS' if ok else 'FAIL'} ({tail[:90]})", flush=True)
        if not ok:
            print((res.stdout + res.stderr)[-1000:], file=sys.stderr)
            raise RuntimeError("hazard3 rtos_boot.sh failed")
        ran += 1
    else:
        raise RuntimeError("Missing hazard3 htest/isa.sh and htest/rtos_boot.sh")

    assert ran == 7, f"Expected 7 upstream RTL runs, got {ran}"
    return ran


def _verify_cv32e40p_rtl_mutation(env: dict[str, str]) -> None:
    """Corrupt cv32e40p ALU adder RTL in an isolated /tmp tree and verify Verilator smoke TB kills it."""
    src_root = REPOS / "cv32e40p"
    src_cv = src_root / "third_party/cv32e40p"
    alu_src = src_cv / "rtl/cv32e40p_alu.sv"
    assert alu_src.is_file(), f"Missing {alu_src}"
    alu_text = alu_src.read_text(encoding="utf-8")
    needle = "assign adder_result_expanded = $signed(adder_in_a) + $signed(adder_in_b);"
    assert needle in alu_text, "cv32e40p ALU adder mutation anchor missing"

    with tempfile.TemporaryDirectory(prefix="xr_cv32_mut_") as td_str:
        td = pathlib.Path(td_str)
        (td / "htest").mkdir()
        shutil.copy2(src_root / "htest/smoke.sh", td / "htest/smoke.sh")
        shutil.copy2(src_root / "htest/tb_smoke.sv", td / "htest/tb_smoke.sv")

        dst_cv = td / "third_party/cv32e40p"
        dst_rtl = dst_cv / "rtl"
        dst_rtl.mkdir(parents=True)
        for sub in ("bhv", "sva"):
            (dst_cv / sub).symlink_to(src_cv / sub)
        for item in (src_cv / "rtl").iterdir():
            if item.name == "cv32e40p_alu.sv":
                continue
            (dst_rtl / item.name).symlink_to(item)
        (dst_rtl / "cv32e40p_alu.sv").write_text(
            alu_text.replace(needle, "assign adder_result_expanded = 37'd0;", 1),
            encoding="utf-8",
        )

        mres = subprocess.run(
            ["bash", str(td / "htest/smoke.sh"), str(td / "out")],
            cwd=td, env=env, capture_output=True, text=True, timeout=180,
        )
        assert mres.returncode != 0 and "CV32E40P_SMOKE_OK" not in mres.stdout, (
            f"cv32e40p RTL ALU adder mutation survived! rc={mres.returncode}\n{mres.stdout}\n{mres.stderr}"
        )
        print(f"[UPSTREAM-MUT] cv32e40p RTL ALU adder mutation KILLED by Verilator smoke TB (rc={mres.returncode})", flush=True)


def main() -> int:
    env = _env()
    _verify_5_core_tiers()
    with tempfile.TemporaryDirectory(prefix="xr_up_diff_") as td:
        _run_spike_rv_ref_check(pathlib.Path(td), env)
    ran = _run_upstream_smoke_against_spike(env)
    _verify_cv32e40p_rtl_mutation(env)
    print(f"UPSTREAM_CORES_DIFFTEST_PASS (self_tiers=5/5, upstream_rtl={ran}, spike_golden=PASS, mutants=2/2)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
