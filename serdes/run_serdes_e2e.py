#!/usr/bin/env python3
"""Three-language SerDes RNM co-simulation, golden difftest, and RTL mutant gate.

Combines:
  - simbehav/hwsrc/rnm/{serdes_channel_rnm.sv, serdes_afe_rnm.sv} (SV-RNM)
  - ipnet/packages/serdes/rtl/*.sv (Chisel 7 emitted DSP/CDR/FEC/Eye)
  - xrphy BH-compiled LinkTrain + SourceSyncDdr
"""
from __future__ import annotations
import os
import pathlib
import random
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import golden_serdes as gold


def find_ws_root() -> pathlib.Path:
    for cand in [
        pathlib.Path(os.environ.get("XR_WS", "")) if os.environ.get("XR_WS") else None,
        HERE.parent.parent,
        pathlib.Path("/tmp/ws"),
    ]:
        if cand and (cand / "simbehav").is_dir() and (cand / "xrphy").is_dir() and (cand / "ipnet").is_dir():
            return cand
    raise SystemExit("FAIL: cannot locate workspace containing simbehav, xrphy, ipnet, xrabi")


def run(cmd: list[str], cwd: pathlib.Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"cmd failed ({r.returncode}): {cmd}\n{r.stdout}\n{r.stderr}")
    return r


def verify_golden_models() -> None:
    # 1. -12 dB NRZ LMS eye-height opening >= 2.5x
    nrz = gold.lms_dfe_eval(profile=2, pam4=False, n_syms=2000)
    print(f"GOLDEN NRZ -12dB: {nrz}")
    assert nrz["opening_ratio"] >= 2.5, f"NRZ -12dB eye opening {nrz['opening_ratio']} < 2.5x"

    # 2. -20 dB PAM4 LMS + DFE eye-height opening >= 2.5x
    pam4 = gold.lms_dfe_eval(profile=3, pam4=True, n_syms=2000)
    print(f"GOLDEN PAM4 -20dB: {pam4}")
    assert pam4["opening_ratio"] >= 2.5, f"PAM4 -20dB eye opening {pam4['opening_ratio']} < 2.5x"

    # 3. RS(528,514) (t=7) and RS(544,514) (t=15) burst error correction to 0 residual errors
    rng = random.Random(42)
    for name, k, two_t, n_err in [("RS528", 514, 14, 7), ("RS544", 514, 30, 15)]:
        msg = [rng.randrange(1024) for _ in range(k)]
        cw = gold.rs_encode(msg, two_t)
        assert all(v == 0 for v in gold.rs_syndromes(cw, two_t)), f"{name} clean syndrome nonzero"
        corrupted = list(cw)
        for i in range(n_err):
            pos = 100 + i
            corrupted[pos] ^= rng.randrange(1, 1024)
        fixed, n_fix = gold.rs_correct(corrupted, two_t)
        assert n_fix == n_err and fixed == cw, f"{name} failed to correct {n_err} burst errors (n_fix={n_fix})"
        assert all(v == 0 for v in gold.rs_syndromes(fixed, two_t))
        print(f"GOLDEN {name}: corrected {n_err}/{n_err} burst symbol errors -> 0 residual")

    # 4. FireCode clean codeword parity check
    bits = [rng.randrange(2) for _ in range(128)]
    p = gold.firecode_parity(bits)
    p_bits = [(p >> (31 - i)) & 1 for i in range(32)]
    assert gold.firecode_parity(bits + p_bits) == 0, "FireCode zero syndrome failed"
    print("GOLDEN FireCode: clean codeword syndrome == 0")


def build_xrphy_rtl(ws: pathlib.Path, out_dir: pathlib.Path) -> None:
    xrphy = ws / "xrphy"
    bdir = out_dir / "b"
    bdir.mkdir(parents=True, exist_ok=True)
    vdir = out_dir / "v"
    vdir.mkdir(parents=True, exist_ok=True)
    hw_dirs = sorted(str(p) for p in list(ws.glob("*/hwsrc")) + list(ws.glob("*/hwsrc/*")) if p.is_dir())
    pf = ":".join([str(xrphy / "formal")] + hw_dirs) + ":+"
    for mod, bsv in [
        ("mkLinkTrainFormalTop", "LinkTrainFormalTop.bsv"),
        ("mkSourceSyncDdrFormalTop", "SourceSyncDdrFormalTop.bsv"),
    ]:
        run([
            "bsc", "+RTS", "-K512m", "-RTS", "-verilog", "-u",
            "-bdir", str(bdir), "-vdir", str(vdir), "-info-dir", str(bdir),
            "-p", pf, "-g", mod, str(xrphy / "formal" / bsv),
        ])


def build_and_run_cosim(
    ws: pathlib.Path,
    xrphy_v: pathlib.Path,
    chisel_rtl: pathlib.Path,
    rnm_dir: pathlib.Path,
    tb_sv: pathlib.Path,
    obj_dir: pathlib.Path,
    loss_profile: int,
    ppm: float,
    run_ui: int,
) -> subprocess.CompletedProcess:
    sv_files = (
        [str(tb_sv)]
        + sorted(str(p) for p in rnm_dir.glob("*.sv"))
        + sorted(str(p) for p in chisel_rtl.glob("*.sv"))
        + sorted(str(p) for p in xrphy_v.glob("*.v"))
    )
    run([
        "verilator", "--binary", "--timing", "-j", "0",
        "-Wno-fatal", "-Wno-UNUSEDSIGNAL", "-Wno-WIDTH",
        "--top-module", "tb_serdes_rnm",
        f"-GLOSS_PROFILE={loss_profile}",
        f"-GPPM_OFFSET={ppm}",
        f"-GRUN_UI={run_ui}",
        "--Mdir", str(obj_dir),
        *sv_files,
    ])
    return run([str(obj_dir / "Vtb_serdes_rnm")], check=False)


def replace_once(path: pathlib.Path, old: str, new: str) -> None:
    import re
    txt = path.read_text(encoding="utf-8")
    if old.startswith("RE:"):
        out, n = re.subn(old[3:], new, txt, count=1, flags=re.S)
        assert n == 1, f"Mutant regex not matched in {path.name}: {old}"
        path.write_text(out, encoding="utf-8", newline="\n")
    else:
        assert old in txt, f"Mutant anchor not found in {path.name}: {old}"
        path.write_text(txt.replace(old, new, 1), encoding="utf-8", newline="\n")


def run_mutant_kills(ws: pathlib.Path, xrphy_v: pathlib.Path, work: pathlib.Path) -> None:
    chisel_src = ws / "ipnet" / "packages" / "serdes" / "rtl"
    rnm_src = ws / "simbehav" / "hwsrc" / "rnm"
    tb_sv = HERE / "tb_serdes_rnm.sv"

    mutants = [
        ("pi_gray_corrupt", "chisel", "PiLoop.sv",
         "assign io_piCodeGray = {phaseAcc[17], phaseAcc[16:12] ^ phaseAcc[17:13]};",
         "assign io_piCodeGray = phaseAcc[17:12];"),
        ("pi_freq_overflow", "chisel", "PiLoop.sv",
         "assign io_freqAcc = freqR;",
         "assign io_freqAcc = 18'sd12000;"),
        ("rs_uncorr_stuck_high", "chisel", "RsFec.sv",
         "RE:assign io_uncorrFlag =.*?;",
         "assign io_uncorrFlag = 1'h1;"),
        ("afe_pi_lock_break", "rnm", "serdes_afe_rnm.sv",
         "pi_locked <= 1'b1;",
         "pi_locked <= 1'b0;"),
        ("lt_timeout_stuck", "xrphy", "mkLinkTrainFormalTop.v",
         "RE:assign timedOut =.*?;",
         "assign timedOut = 1'b1;"),
        ("ssd_mask_zero", "xrphy", "mkSourceSyncDdrFormalTop.v",
         "RE:assign activeLanes =.*?;",
         "assign activeLanes = 4'd0;"),
    ]

    killed = 0
    for name, kind, fname, old, new in mutants:
        mdir = work / f"mut_{name}"
        cdir = mdir / "chisel"
        rdir = mdir / "rnm"
        xdir = mdir / "xrphy"
        shutil.copytree(chisel_src, cdir)
        shutil.copytree(rnm_src, rdir)
        shutil.copytree(xrphy_v, xdir)
        target = (cdir if kind == "chisel" else rdir if kind == "rnm" else xdir) / fname
        replace_once(target, old, new)
        res = build_and_run_cosim(ws, xdir, cdir, rdir, tb_sv, mdir / "obj", 2, 500.0, 5000)
        assert "FAIL_COSIM" in res.stdout, f"MUTANT SURVIVED: {name}\n{res.stdout}"
        killed += 1
        print(f"KILLED MUTANT ({killed}/{len(mutants)}) {name}: rc={res.returncode} {res.stdout.strip().splitlines()[-1] if res.stdout.strip() else ''}")
    assert killed == len(mutants) and killed >= 6


def main() -> None:
    ws = find_ws_root()
    verify_golden_models()

    with tempfile.TemporaryDirectory(prefix="serdes_e2e_") as td:
        work = pathlib.Path(td)
        build_xrphy_rtl(ws, work / "xrphy")
        xrphy_v = work / "xrphy" / "v"
        chisel_rtl = ws / "ipnet" / "packages" / "serdes" / "rtl"
        rnm_dir = ws / "simbehav" / "hwsrc" / "rnm"
        tb_sv = HERE / "tb_serdes_rnm.sv"

        for label, profile, ppm in [
            ("nrz_12db_pos500ppm", 2, 500.0),
            ("nrz_12db_neg500ppm", 2, -500.0),
            ("pam4_20db_pos500ppm", 3, 500.0),
        ]:
            res = build_and_run_cosim(ws, xrphy_v, chisel_rtl, rnm_dir, tb_sv, work / f"obj_{label}", profile, ppm, 100000)
            print(f"COSIM {label}: rc={res.returncode} {res.stdout.strip()}")
            assert res.returncode == 0 and "PASS_COSIM" in res.stdout, f"{label} failed:\n{res.stdout}\n{res.stderr}"

        run_mutant_kills(ws, xrphy_v, work)
    print("PASS: ALL SERDES E2E CHECKS, GOLDEN DIFFTEST, AND 6/6 MUTANT KILLS PASSED")


if __name__ == "__main__":
    main()
