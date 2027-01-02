#!/usr/bin/env python3
"""BP55: Pre-silicon FPGA multi-board (ECP5 / ALINX PI-ZN020 / ALINX AX7203) XDC & xc7 yosys gate."""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile
import yaml

from xirang.core.resolve import resolve
import xirang.out.export  # noqa: F401
from xirang.out.target import Ctx, pick
from xirang.ws import find

REPOS_ROOT = pathlib.Path(os.environ.get("OXR_REPOS", str(pathlib.Path.home() / "xr" / "repos")))
FG_ROOT = REPOS_ROOT / "fpgatarget"


def _export_board_xdc(board_yaml: pathlib.Path, work: pathlib.Path) -> str:
    ipd = work / "demo_soc"
    ipd.mkdir(parents=True, exist_ok=True)
    (ipd / "ip.yaml").write_text(
        yaml.safe_dump(
            {
                "name": "demo_soc",
                "version": "0.1.0",
                "spec": "2.0",
                "kind": "ip",
                "contract": {"ctrl": {"shape": "flat", "aw": 12, "dw": 32}},
                "pinout": {"from": str(board_yaml)},
                "emit": [
                    {
                        "kind": "bsv",
                        "package": "DemoSoc",
                        "module": "mkDemoSoc",
                        "config_type": "DemoSocCfg",
                        "interface": "DemoSocIfc",
                        "pins": [
                            {"name": "uart_tx", "type": "Bit#(1)"},
                            {"name": "uart_rx", "type": "Bit#(1)"},
                            {"name": "led0", "type": "Bit#(1)"},
                        ],
                    }
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    pkgs = find.index([work])
    res = resolve("demo_soc", [work])
    return pick("xdc").render(Ctx(res=res, pkgs=pkgs))


def main() -> int:
    assert FG_ROOT.is_dir(), f"fpgatarget repo missing at {FG_ROOT}"
    ecp5 = yaml.safe_load((FG_ROOT / "price" / "fpgatarget.yaml").read_text(encoding="utf-8"))
    xc7 = yaml.safe_load((FG_ROOT / "price" / "xc7.yaml").read_text(encoding="utf-8"))
    assert len(ecp5["entries"]) == 122, len(ecp5["entries"])
    assert len(xc7["entries"]) == 122, len(xc7["entries"])
    assert set(ecp5["entries"]) == set(xc7["entries"]), "ECP5 and xc7 entry key mismatch"
    assert xc7["entries"]["rvcore"]["base"]["fixed"] > 0

    with tempfile.TemporaryDirectory(prefix="oxr_fpga_pre_") as td:
        w = pathlib.Path(td)
        # 1. PI-ZN020-F1-1 (xc7z020clg400-1)
        xdc_zn = _export_board_xdc(FG_ROOT / "boards" / "alinx_pi_zn020.yaml", w / "zn020")
        assert "Target part: xc7z020clg400-1" in xdc_zn
        assert "PACKAGE_PIN U18 [get_ports {clk}]" in xdc_zn
        assert "PACKAGE_PIN PU18" not in xdc_zn
        assert "create_clock -period 20.000 -name clk [get_ports {clk}]" in xdc_zn
        assert "set_property CFGBVS VCCO [current_design]" in xdc_zn

        # 2. AX7203 (xc7a200tfbg484-2)
        xdc_ax = _export_board_xdc(FG_ROOT / "boards" / "alinx_ax7203.yaml", w / "ax7203")
        assert "Target part: xc7a200tfbg484-2" in xdc_ax
        assert "PACKAGE_PIN R4 [get_ports {sys_clk_p}]" in xdc_ax
        assert "PACKAGE_PIN PR4" not in xdc_ax
        assert "PACKAGE_PIN T4 [get_ports {sys_clk_n}]" in xdc_ax
        assert "IOSTANDARD DIFF_SSTL15 [get_ports {sys_clk_p}]" in xdc_ax
        assert "PACKAGE_PIN T6 [get_ports {rst_n}]" in xdc_ax
        assert "IOSTANDARD LVCMOS15 [get_ports {rst_n}]" in xdc_ax
        assert "create_clock -period 5.000 -name sys_clk [get_ports {sys_clk_p}]" in xdc_ax
        assert "set_property BITSTREAM.GENERAL.COMPRESS TRUE [current_design]" in xdc_ax

    # 3. Synthesize board RTL shells via open-source yosys synth_xilinx -family xc7
    for rtl_rel, top, prims in (
        ("rtl/artix7_board_clk_rst.v", "artix7_board_clk_rst", ("IBUFDS", "MMCME2_ADV", "BUFG")),
        ("rtl/zynq7_ps_pl_shell.v", "zynq7_ps_pl_shell", ("BUFG", "BUFGMUX")),
        ("rtl/artix7_serdes_shell.v", "artix7_serdes_shell", ("GTPE2_CHANNEL", "OSERDESE2", "ISERDESE2")),
    ):
        r = subprocess.run(
            ["yosys", "-p", f"read_verilog {FG_ROOT / rtl_rel}; synth_xilinx -family xc7 -top {top}; stat"],
            text=True, capture_output=True, check=False, timeout=90,
        )
        assert r.returncode == 0, f"yosys failed on {top}: {r.stderr}"
        for pr in prims:
            assert pr in r.stdout, f"primitive {pr} missing in {top}"

    print("[fpga_presilicon] FPGA_BOARDS_PRESILICON_ALL_PASS (xc7_entries=122/122, boards=3, shells=3)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
