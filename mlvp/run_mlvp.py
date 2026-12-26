#!/usr/bin/env python3
"""MLVP verification suite: XS-MLVP/picker v3.1.1 + uc-toffee 2.5.0 + funcov + UCAgent."""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ALU_V = """module xr_alu_dut (
    input         clk,
    input         rst_n,
    input         valid_in,
    input  [1:0]  op,
    input  [31:0] a,
    input  [31:0] b,
    output reg        valid_out,
    output reg [31:0] y
);
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            valid_out <= 1'b0;
            y         <= 32'd0;
        end else begin
            valid_out <= valid_in;
            case (op)
                2'd0: y <= a + b;
                2'd1: y <= a - b;
                2'd2: y <= a & b;
                2'd3: y <= a ^ b;
            endcase
        end
    end
endmodule
"""

TEST_ALU_PY = """import pytest
from picker_out_alu import DUTxr_alu_dut
from toffee import (
    Bin,
    ClockCycles,
    CoverGroupDef,
    CoverPointDef,
    CoverageDatabase,
    Execution,
    XCommClockBackend,
)


def alu_ref(op: int, a: int, b: int) -> int:
    if op == 0:
        return (a + b) & 0xFFFFFFFF
    if op == 1:
        return (a - b) & 0xFFFFFFFF
    if op == 2:
        return (a & b) & 0xFFFFFFFF
    return (a ^ b) & 0xFFFFFFFF


@pytest.mark.asyncio
async def test_alu_all_ops(tmp_path):
    definition = CoverGroupDef(
        "alu_ops",
        (
            CoverPointDef(
                "op",
                {
                    "ADD": Bin.values(0),
                    "SUB": Bin.values(1),
                    "AND": Bin.values(2),
                    "XOR": Bin.values(3),
                },
            ),
        ),
    )
    cov = definition.instantiate("xr_alu")
    dut = DUTxr_alu_dut()
    dut.InitClock("clk")
    backend = XCommClockBackend(dut)
    try:
        async with Execution(backend):
            dut.rst_n.Set(0)
            dut.valid_in.Set(0)
            await ClockCycles(dut.clk, 2)
            dut.rst_n.Set(1)
            await ClockCycles(dut.clk, 1)

            vectors = [
                (0, 0x12345678, 0x00000001),
                (1, 0x80000000, 0x00000001),
                (2, 0xF0F0F0F0, 0x0FF00FF0),
                (3, 0xAAAAAAAA, 0x55555555),
                (3, 0xAAAAFFFF, 0x5555AAAA),
            ]
            for op, a, b in vectors:
                dut.valid_in.Set(1)
                dut.op.Set(op)
                dut.a.Set(a)
                dut.b.Set(b)
                await ClockCycles(dut.clk, 1)
                dut.valid_in.Set(0)
                await ClockCycles(dut.clk, 1)
                assert dut.valid_out.U() == 1
                assert dut.y.U() == alu_ref(op, a, b)
                cov.sample({"op": op})

        cov.assert_coverage(100)
        report = tmp_path / "functional.json"
        CoverageDatabase([cov]).write_json(report)
        assert report.exists() and report.stat().st_size > 0
    finally:
        dut.Finish()
"""


def run(cmd, cwd, env=None):
    print(f"$ {' '.join(cmd)}")
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    if r.stdout:
        print(r.stdout.rstrip())
    if r.stderr:
        print(r.stderr.rstrip(), file=sys.stderr)
    if r.returncode != 0:
        raise AssertionError(f"Command failed rc={r.returncode}: {' '.join(cmd)}")
    return r


def main() -> int:
    in_ci = os.environ.get("CI", "").lower() == "true"
    picker = shutil.which("picker")
    if not picker:
        if in_ci:
            raise RuntimeError("picker not found in PATH")
        print("mlvp: picker not installed locally; skipping local run (CI will run full suite)")
        return 0

    with tempfile.TemporaryDirectory(prefix="xr_mlvp_") as tmp:
        work = pathlib.Path(tmp)
        rtl = work / "xr_alu_dut.v"
        rtl.write_text(ALU_V, encoding="utf-8")

        out_dir = work / "picker_out_alu"
        run(
            [
                picker,
                "export",
                str(rtl),
                "--sname",
                "xr_alu_dut",
                "--tname",
                "xr_alu_dut",
                "--lang",
                "python",
                "--sim",
                "verilator",
                "--tdir",
                str(out_dir),
                "--autobuild",
                "true",
                "-w",
                "wave.fst",
            ],
            work,
        )
        (work / "test_alu.py").write_text(TEST_ALU_PY, encoding="utf-8")

        junit_path = work / "mlvp_junit.xml"
        run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                f"--junitxml={junit_path}",
                "test_alu.py",
            ],
            work,
        )
        assert junit_path.exists(), "MLVP pytest did not produce JUnit XML"
        if in_ci:
            shutil.copy2(junit_path, pathlib.Path.cwd() / "mlvp_junit.xml")
        root = ET.parse(junit_path).getroot()
        for ts in root.iter("testsuite"):
            assert int(ts.attrib.get("failures", "0")) == 0
            assert int(ts.attrib.get("errors", "0")) == 0

        fsts = list(work.rglob("*.fst"))
        assert fsts and fsts[0].stat().st_size > 0, "wave.fst missing or empty"

        # Real RTL datapath mutation kill (corrupt XOR op -> OR op, re-export via picker, verify toffee pytest FAILS)
        mut_work = work / "mut"
        mut_work.mkdir()
        mut_rtl = mut_work / "xr_alu_dut.v"
        needle = "2'd3: y <= a ^ b;"
        assert needle in ALU_V, "MLVP mutation anchor missing"
        mut_rtl.write_text(ALU_V.replace(needle, "2'd3: y <= a | b;", 1), encoding="utf-8")
        run(
            [
                picker,
                "export",
                str(mut_rtl),
                "--sname",
                "xr_alu_dut",
                "--tname",
                "xr_alu_dut",
                "--lang",
                "python",
                "--sim",
                "verilator",
                "--tdir",
                str(mut_work / "picker_out_alu"),
                "--autobuild",
                "true",
            ],
            mut_work,
        )
        (mut_work / "test_alu.py").write_text(TEST_ALU_PY, encoding="utf-8")
        mres = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "test_alu.py"],
            cwd=mut_work, capture_output=True, text=True, timeout=180,
        )
        assert mres.returncode != 0 and "FAILED" in (mres.stdout + mres.stderr), (
            f"MLVP DUT RTL mutation (XOR->OR) survived! rc={mres.returncode}\n{mres.stdout}\n{mres.stderr}"
        )
        print(f"mlvp: DUT RTL mutation (XOR->OR) KILLED by picker+toffee (rc={mres.returncode})", flush=True)

        if shutil.which("ucagent") or in_ci:
            run([sys.executable, "-c", "import ucagent; print('UCAgent:', ucagent.__file__)"], work)

    print("mlvp: ALL PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
