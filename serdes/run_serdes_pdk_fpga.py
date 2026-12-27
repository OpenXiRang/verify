#!/usr/bin/env python3
"""Wave 7 (BP38) multi-PDK physical leaf & FPGA transceiver verification gate.

Checks:
  1. XR-TECH-003 5-view port parity on serdes_pi, serdes_fe, serdes_diffio
     across pdksky130, pdkihp130, and pdkics55.
  2. Real ngspice BSIM4 measurements recorded in analog/receipt.yaml
     (delay_monotonic=true, diff_eye_vpp_mv > 100, and pdkics55 explicitly
      tagged surrogate_calibrated with upstream_encrypted_untouched=true).
  3. Live Yosys synth_ecp5 (DCUA/ODDRX2F/IDDRX2F) and synth_xilinx -family xc7
     (GTPE2_CHANNEL/OSERDESE2/ISERDESE2) on fpgatarget/rtl/*_serdes_shell.v.
"""
from __future__ import annotations
import os
import pathlib
import re
import subprocess
import yaml

MACROS = {
    "serdes_pi": {"clk_in", "pi_code_0", "pi_code_1", "pi_code_2", "pi_code_3", "pi_code_4", "pi_code_5", "pi_en", "clk_out", "pi_locked"},
    "serdes_fe": {"tx_seg_0", "tx_seg_1", "tx_seg_2", "tx_seg_3", "elec_idle", "vref_0", "vref_1", "vref_2", "vref_3", "vref_4", "vref_5", "rx_p", "rx_n", "rx_out_0", "rx_out_1", "rx_out_2", "rx_out_3"},
    "serdes_diffio": {"tx_diff_en", "term50_en", "cm_en", "pad_p", "pad_n", "los"},
}


def find_repo(name: str) -> pathlib.Path:
    for base in [
        pathlib.Path(os.environ.get("XR_REPOS", "")) if os.environ.get("XR_REPOS") else None,
        pathlib.Path(__file__).resolve().parents[2],
        pathlib.Path.home() / "xr" / "repos",
    ]:
        if base and (base / name).is_dir():
            return base / name
    raise FileNotFoundError(f"Missing repo {name}")


def check_pdk(repo_name: str, require_surrogate: bool) -> None:
    repo = find_repo(repo_name)
    adir = repo / "analog"
    for mbase, expected in MACROS.items():
        mname = f"{repo_name}_{mbase}"
        vt = (adir / f"{mbase}.v").read_text(encoding="utf-8")
        vm = re.search(rf"module\s+{mname}\s*\(([^)]+)\)", vt)
        assert vm and {x.strip() for x in vm.group(1).split(",") if x.strip()} == expected, f"{repo_name}/{mbase}.v mismatch"
        lt = (adir / f"{mbase}.lib").read_text(encoding="utf-8")
        assert set(re.findall(r"(?<!pg_)pin\s*\(([a-zA-Z0-9_]+)\)", lt)) == expected, f"{repo_name}/{mbase}.lib mismatch"
        et = (adir / f"{mbase}.lef").read_text(encoding="utf-8")
        assert (set(re.findall(r"^\s*PIN\s+([a-zA-Z0-9_]+)$", et, re.M)) - {"VDD", "VSS"}) == expected, f"{repo_name}/{mbase}.lef mismatch"
        st = (adir / f"{mbase}.sp").read_text(encoding="utf-8")
        sm = re.search(rf"\.subckt\s+{mname}\s+(.+)", st)
        assert sm and (set(sm.group(1).split()) - {"VDD", "VSS"}) == expected, f"{repo_name}/{mbase}.sp mismatch"
        rt = (adir / f"{mbase}_rnm.sv").read_text(encoding="utf-8")
        assert set(re.findall(r"\b(?:input|output|inout)\s+logic\s+([a-zA-Z0-9_]+)", rt)) == expected, f"{repo_name}/{mbase}_rnm.sv mismatch"

    rcpt = yaml.safe_load((adir / "receipt.yaml").read_text(encoding="utf-8"))
    ng = rcpt["serdes_ngspice_bsim4"]
    assert ng["delay_monotonic"] is True, f"{repo_name}: PI delay not monotonic"
    assert float(ng["diff_eye_vpp_mv"]) > 100.0, f"{repo_name}: eye too small"
    if require_surrogate:
        assert rcpt.get("model_provenance") == "surrogate_calibrated", "pdkics55 must declare surrogate_calibrated"
        assert rcpt.get("upstream_encrypted_untouched") is True, "pdkics55 must confirm upstream_encrypted_untouched"
    print(f"PASS {repo_name}: 3x5-view XR-TECH-003 parity + ngspice eye={ng['diff_eye_vpp_mv']}mV PI={ng['pi_delay_ps']}")


def check_fpga() -> None:
    fpga = find_repo("fpgatarget")
    for fn, cmd, prims in [
        ("rtl/ecp5_serdes_shell.v", "synth_ecp5 -top ecp5_serdes_shell", ["DCUA", "ODDRX2F", "IDDRX2F"]),
        ("rtl/artix7_serdes_shell.v", "synth_xilinx -family xc7 -top artix7_serdes_shell", ["GTPE2_CHANNEL", "OSERDESE2", "ISERDESE2"]),
    ]:
        r = subprocess.run(["yosys", "-p", f"read_verilog {fn}; {cmd}; stat"], cwd=fpga, capture_output=True, text=True, check=True)
        for prim in prims:
            assert prim in r.stdout, f"Missing {prim} in {fn} synthesis"
        print(f"PASS fpgatarget {fn}: preserved {prims}")


def main() -> None:
    check_pdk("pdksky130", False)
    check_pdk("pdkihp130", False)
    check_pdk("pdkics55", True)
    check_fpga()
    print("SERDES_PDK_FPGA_ALL_PASS")


if __name__ == "__main__":
    main()
