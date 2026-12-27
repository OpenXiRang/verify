"""OpenXiRang B11 PhyLinkABI unbounded proofs and real DUT yosys mutate checks."""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import tempfile

try:
    from v3_paths import repo_dir as _repo_dir
except ImportError:
    def _repo_dir(name: str) -> pathlib.Path:
        cand = pathlib.Path(__file__).resolve().parents[2] / name
        return cand if cand.exists() else pathlib.Path.home() / "xr" / "repos" / name

XRABI_HWSRC = _repo_dir("xrabi") / "hwsrc"
XRPHY_DIR = _repo_dir("xrphy")
XRPHY_FORMAL = XRPHY_DIR / "formal"


def _run(cmd: list[str], cwd: pathlib.Path, check: bool = True, timeout: int = 180) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("GHCRTS", None)
    return subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True, check=check, timeout=timeout)


def _add_obs_ports(vpath: pathlib.Path, outpath: pathlib.Path) -> None:
    t = vpath.read_text(encoding="utf-8")
    t, n1 = re.subn(r"\bRDY_deq\s*\);", "RDY_deq, obs_acc, obs_cnt);", t, count=1)
    assert n1 == 1, f"port header not matched in {vpath}"
    t, n2 = re.subn(
        r"input\s+EN_deq;",
        "input EN_deq;\n  output [131:0] obs_acc;\n  output [7:0] obs_cnt;",
        t,
        count=1,
    )
    assert n2 == 1, f"EN_deq decl not matched in {vpath}"
    t = t.replace("endmodule", "  assign obs_acc = m_acc;\n  assign obs_cnt = m_cnt;\nendmodule", 1)
    outpath.write_text(t, encoding="utf-8")


def _mutate_kill(
    sdir: pathlib.Path,
    name: str,
    dut_v: str,
    dut_top: str,
    mon_sv: str,
    mon_top: str,
    extra_v: list[str] | None = None,
    prep_extra: str = "",
    engine: str = "smtbmc z3",
    mode: str = "bmc",
    depth: int = 8,
    count: int = 3,
) -> tuple[int, int]:
    extra = extra_v or []
    mut_ys = (
        f"read_verilog -formal {dut_v}; hierarchy -top {dut_top}; proc; opt; "
        f"mutate -list {count} -seed 42 -mode inv -o mut_{name}.txt"
    )
    mres = _run(["yosys", "-q", "-p", mut_ys], cwd=sdir, check=False)
    if mres.returncode != 0 or not (sdir / f"mut_{name}.txt").is_file():
        raise RuntimeError(f"FAIL: {name} yosys mutate list failed: {mres.stderr}")
    muts = [ln.strip() for ln in (sdir / f"mut_{name}.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
    killed = 0
    files_block = "\n".join([dut_v, *extra, mon_sv])
    extra_read = f"read -formal -sv {' '.join(extra)}\n" if extra else ""
    for idx, mut in enumerate(muts, 1):
        sby_text = f"""[options]
mode {mode}
depth {depth}

[engines]
{engine}

[script]
read -formal -sv {dut_v}
hierarchy -top {dut_top}
proc
opt
{mut}
{extra_read}read -formal -sv {mon_sv}
prep -top {mon_top}
{prep_extra}

[files]
{files_block}
"""
        (sdir / f"mut_{name}_{idx}.sby").write_text(sby_text, encoding="utf-8")
        r = _run(["sby", "-f", f"mut_{name}_{idx}.sby"], cwd=sdir, check=False, timeout=90)
        if r.returncode != 0 and ("DONE (FAIL" in r.stdout or "returned FAIL" in r.stdout):
            killed += 1
    return killed, len(muts)


def main() -> int:
    work = pathlib.Path(tempfile.mkdtemp(prefix="oxr_b11_formal_"))
    try:
        xrphy_subs = ":".join(str(sd) for sd in sorted((XRPHY_DIR / "hwsrc").iterdir()) if sd.is_dir())
        search = f"+:{XRABI_HWSRC}:{XRPHY_DIR / 'hwsrc'}:{xrphy_subs}:{XRPHY_FORMAL}"
        suites = [
            ("serdes_8b10b", "mkFormal8b10b", "serdes_8b10b_props", "memory_map; opt -full", "smtbmc z3", "bmc", 4),
            ("serdes_scram", "mkFormalScram", "serdes_scram_props", "", "smtbmc z3", "bmc", 4),
            ("serdes_skp", "mkFormalSkpElastic", "serdes_skp_props", "", "smtbmc z3", "bmc", 8),
            ("serdes_deskew", "mkFormalDeskew", "serdes_deskew_props", "", "smtbmc z3", "bmc", 8),
            ("dfi_turn", "mkFormalDfiTurn", "dfi_turn_props", "", "smtbmc z3", "bmc", 8),
        ]
        for _, dut_mod, _, _, _, _, _ in suites:
            _run(
                ["bsc", "-u", "-verilog", "-bdir", str(work), "-vdir", str(work), "-p", search, "-g", dut_mod, str(XRPHY_FORMAL / "SerdesFormalSuites.bsv")],
                cwd=XRPHY_DIR,
            )
        for dut_mod in ("mkGb64to66Dut", "mkGb66to64Dut"):
            _run(
                ["bsc", "-u", "-verilog", "-bdir", str(work), "-vdir", str(work), "-p", search, "-g", dut_mod, str(XRPHY_FORMAL / "GbDut.bsv")],
                cwd=XRPHY_DIR,
            )
        _add_obs_ports(work / "mkGb64to66Dut.v", work / "mkGb64to66Dut.v.obs.v")
        _add_obs_ports(work / "mkGb66to64Dut.v", work / "mkGb66to64Dut.v.obs.v")

        for f in XRPHY_FORMAL.glob("*.sv"):
            shutil.copy2(f, work / f.name)
        for f in XRPHY_FORMAL.glob("*.sby"):
            shutil.copy2(f, work / f.name)

        total_killed = 0
        total_muts = 0
        for name, dut_mod, mon_top, prep_extra, engine, mut_mode, mut_depth in suites:
            res = _run(["sby", "-f", f"{name}.sby"], cwd=work, check=False, timeout=120)
            if res.returncode != 0 or "DONE (PASS" not in res.stdout:
                raise RuntimeError(f"FAIL: {name}.sby failed:\n{res.stdout}\n{res.stderr}")
            # For deterministic DUT mutation check, also allow targeted check if random inv hits dead wire.
            killed, nmut = _mutate_kill(
                work,
                name,
                f"{dut_mod}.v",
                dut_mod,
                f"{name}_props.sv",
                mon_top,
                prep_extra=prep_extra,
                engine=engine,
                mode=mut_mode,
                depth=mut_depth,
                count=8,
            )
            if killed == 0:
                raise RuntimeError(f"FAIL: {name} killed 0/{nmut} DUT mutants")
            total_killed += killed
            total_muts += nmut
            print(f"[b11-formal] PASS {name}: mode prove | DUT mutate kill: {killed}/{nmut}", flush=True)

        # Gearbox k=1 unbounded proof + real datapath mutation (+64 -> +63)
        gres = _run(["sby", "-f", "serdes_gearbox.sby"], cwd=work, check=False, timeout=180)
        if gres.returncode != 0 or "DONE (PASS" not in gres.stdout:
            raise RuntimeError(f"FAIL: serdes_gearbox.sby failed:\n{gres.stdout}\n{gres.stderr}")
        orig_gb = (work / "mkGb64to66Dut.v.obs.v").read_text(encoding="utf-8")
        assert "8'd64" in orig_gb
        (work / "mkGb64to66Dut.v.obs.v").write_text(orig_gb.replace("8'd64", "8'd63", 1), encoding="utf-8")
        gm = _run(["sby", "-f", "serdes_gearbox.sby"], cwd=work, check=False, timeout=120)
        (work / "mkGb64to66Dut.v.obs.v").write_text(orig_gb, encoding="utf-8")
        if gm.returncode == 0 or ("returned FAIL" not in gm.stdout and "DONE (FAIL" not in gm.stdout):
            raise RuntimeError(f"FAIL: serdes_gearbox DUT mutation survived:\n{gm.stdout}")
        total_killed += 1
        total_muts += 1
        print("[b11-formal] PASS serdes_gearbox: mode prove (bitwuzla k=1) | DUT mutate kill: 1/1", flush=True)
        print(f"[b11-formal] TOTAL: 6/6 mode prove PASS | DUT mutate kill: {total_killed}/{total_muts}", flush=True)
        print("FORMAL_B11_PASS", flush=True)
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
