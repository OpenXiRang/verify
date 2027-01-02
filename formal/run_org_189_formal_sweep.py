#!/usr/bin/env python3
"""BP61: Whole-organization AssemblyIR x TickIR formal sweep across indexed packages + 2-copy Z3 sigma check."""
from __future__ import annotations

import os
import pathlib
import tempfile
import yaml

from xirang.formal import (
    lift_verilog_to_tickir,
    verify_pkg_sched_formal,
    verify_workspace_formal,
)

VERIFY_ROOT = pathlib.Path(__file__).resolve().parent.parent
REPOS_ROOT = pathlib.Path(os.environ.get("OXR_REPOS", str(pathlib.Path.home() / "xr" / "repos")))
XR_ROOT = pathlib.Path(os.environ.get("OXR_XIRANG", str(pathlib.Path.home() / "xr" / "xirang")))
SPEC_ROOT = pathlib.Path(os.environ.get("OXR_XRSPEC", str(pathlib.Path.home() / "xr" / "xrspec")))


def main() -> int:
    idx_file = REPOS_ROOT / "index" / "packages.yaml"
    assert idx_file.is_file(), f"Missing index/packages.yaml at {idx_file}"
    idx = yaml.safe_load(idx_file.read_text(encoding="utf-8"))["packages"]

    checked = 0
    failed = []
    tot_regs = 0
    tot_fields = 0
    tot_sigma_decls = 0

    for pid, meta in sorted(idx.items()):
        if meta.get("legacy") or "replaced_by" in meta:
            continue
        rn = meta["repo"]
        if rn == "xirang":
            rp = XR_ROOT
        elif rn == "xrspec":
            rp = SPEC_ROOT
        else:
            rp = REPOS_ROOT / ("openxirang.github.io" if rn == "OpenXiRang.github.io" else rn)
        sub = meta.get("subdir", ".")
        pdir = rp if sub in (".", "", None) else rp / sub
        if not (pdir / "ip.yaml").is_file():
            continue
        res = verify_workspace_formal(pdir)
        checked += 1
        tot_regs += int(res.get("registers_proved", 0))
        tot_fields += int(res.get("fields_proved", 0))
        tot_sigma_decls += int(res.get("sigma_decls_checked", 0)) or sum(
            1 for pr in (res.get("packages") or {}).values() if pr.get("XR-SCHED-FORMAL", {}).get("has_sigma")
        )
        if not res.get("ok"):
            failed.append((pid, res))

    assert not failed, f"Org formal sweep failures ({len(failed)}): {failed[:5]}"
    assert checked >= 140, f"Too few indexed packages swept: {checked}"
    assert tot_regs >= 1200 and tot_fields >= 700, f"Unexpected reg/field count: regs={tot_regs} fields={tot_fields}"
    assert tot_sigma_decls >= 100, f"Expected >= 100 sigma decls checked, got {tot_sigma_decls}"

    # 2. 2-copy Z3 relational sched.sigma non-interference on real lifted Verilog + negative mutant kill
    soc_sv = VERIFY_ROOT / "formal" / "rtl" / "SocMmioW1cTop.sv"
    mod = lift_verilog_to_tickir(soc_sv, top="SocMmioW1cTop")
    # Declare exact sigma: only bus_addr -> bus_rdata has combinational feedthrough; uart_ctrl_q & gpio_ctrl_q are registered!
    ip_good = {"name": "soc_mmio", "sched": {"sigma": [["bus_addr", "bus_rdata"]]}}
    r_good = verify_pkg_sched_formal(ip_good, mod)
    assert r_good["ok"] and r_good["checked_pairs"] >= 6, f"Relational sigma proof failed: {r_good}"

    # Negative mutant: omit bus_addr -> bus_rdata from sigma -> 2-copy Z3 miter MUST catch hidden combinational feedthrough!
    ip_bad = {"name": "soc_mmio", "sched": {"sigma": []}}
    r_bad = verify_pkg_sched_formal(ip_bad, mod)
    assert not r_bad["ok"] and any(v.get("input") == "bus_addr" and v.get("output") == "bus_rdata" for v in r_bad["violations"]), r_bad

    # 3. Also verify OooDualBankRob: exact single combinational path is ckpt_flush -> ret_fire (89/90 pairs registered)
    rob_sv = VERIFY_ROOT / "formal" / "rtl" / "OooDualBankRob.sv"
    rob_mod = lift_verilog_to_tickir(rob_sv, top="OooDualBankRob")
    ip_rob = {
        "name": "ooo_rob",
        "sched": {"sigma": [["ckpt_flush", "ret_fire"]]},
    }
    r_rob = verify_pkg_sched_formal(ip_rob, rob_mod)
    assert r_rob["ok"] and r_rob["checked_pairs"] >= 80, f"OooDualBankRob relational sigma failed: {r_rob}"
    ip_rob_bad = {"name": "ooo_rob", "sched": {"sigma": []}}
    r_rob_bad = verify_pkg_sched_formal(ip_rob_bad, rob_mod)
    assert not r_rob_bad["ok"] and any(
        v.get("input") == "ckpt_flush" and v.get("output") == "ret_fire" for v in r_rob_bad["violations"]
    ), r_rob_bad

    print(
        f"[org_formal_sweep] ORG_189_FORMAL_SWEEP_PASS "
        f"(pkgs={checked}, fail=0, regs={tot_regs}, fields={tot_fields}, "
        f"sigma_decls={tot_sigma_decls}, z3_rel_pairs={r_good['checked_pairs'] + r_rob['checked_pairs']}, mut_killed=2/2)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
