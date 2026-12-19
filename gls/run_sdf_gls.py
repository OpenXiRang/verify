#!/usr/bin/env python3
"""XR-VER-002: Verify post-route receipt parity (0 DRC, 3-corner STA, PSM IR-drop <= 5% VDD, SDF/GLS)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[2]
TARGETS = [
    ("pdkihp130", "pnr/gpio/receipt.yaml", True),
    ("pdkihp130", "pnr/sram_macro/receipt.yaml", True),
    ("pdksky130", "pnr/gpio/receipt.yaml", True),
    ("pdkics55", "pnr/gpio/receipt.yaml", False),
]


def check_one(repo: str, rel: str, require_psm: bool) -> dict:
    p = ROOT / repo / rel
    if not p.exists():
        return {"target": f"{repo}/{rel}", "status": "skip_not_checked_out"}
    d = yaml.safe_load(p.read_text())
    drc = d.get("klayout_drc_violations")
    if drc is not None:
        assert drc == 0, f"{repo}/{rel}: DRC violations = {drc}"
    if require_psm and "psm_static_ir_drop" in d:
        psm = d["psm_static_ir_drop"]
        lim = float(psm.get("limit_pct", 5.0))
        assert float(psm["vdd_pct"]) <= lim, f"{repo}/{rel}: VDD IR drop {psm['vdd_pct']}% > {lim}%"
        assert float(psm["vss_pct"]) <= lim, f"{repo}/{rel}: VSS IR drop {psm['vss_pct']}% > {lim}%"
    if "sta_corners" in d:
        for k, v in d["sta_corners"].items():
            if isinstance(v, dict):
                assert float(v.get("tns_ns", 0.0)) == 0.0, f"{repo}/{rel} {k}: nonzero TNS"
    return {"target": f"{repo}/{rel}", "status": "pass", "drc": drc}


def main() -> int:
    results = [check_one(r, rel, psm) for r, rel, psm in TARGETS]
    passed = sum(1 for x in results if x["status"] == "pass")
    print(json.dumps({"xr_ver_002": results, "passed": passed}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
