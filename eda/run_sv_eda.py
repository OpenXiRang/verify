#!/usr/bin/env python3
"""Multi-tool SystemVerilog verification: Verilator, Verible, pyslang, Yosys, SBY, EBMC, cocotb."""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import argparse
import xml.etree.ElementTree as ET

SV_GOOD = """`timescale 1ns/1ps
module xr_sync_fifo #(
    parameter int WIDTH = 8,
    parameter int DEPTH = 4
) (
    input  logic             clk,
    input  logic             rst_n,
    input  logic             wr_en,
    input  logic [WIDTH-1:0] wr_data,
    input  logic             rd_en,
    output logic [WIDTH-1:0] rd_data,
    output logic             full,
    output logic             empty,
    output logic [2:0]       count
);
    localparam int AW = 2;
    logic [WIDTH-1:0] mem [0:DEPTH-1];
    logic [AW-1:0] wr_ptr, rd_ptr;

    assign full  = (count == 3'(DEPTH));
    assign empty = (count == 3'd0);
    assign rd_data = mem[rd_ptr];

    logic do_wr, do_rd;
    assign do_wr = wr_en && !full;
    assign do_rd = rd_en && !empty;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_ptr <= '0;
            rd_ptr <= '0;
            count  <= '0;
        end else begin
            if (do_wr) begin
                mem[wr_ptr] <= wr_data;
                wr_ptr <= wr_ptr + 2'd1;
            end
            if (do_rd) begin
                rd_ptr <= rd_ptr + 2'd1;
            end
            case ({do_wr, do_rd})
                2'b10: count <= count + 3'd1;
                2'b01: count <= count - 3'd1;
                default: count <= count;
            endcase
        end
    end

`ifdef FORMAL
    initial begin
        wr_ptr = '0;
        rd_ptr = '0;
        count  = '0;
    end
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always_ff @(posedge clk) f_past_valid <= 1'b1;

    always_comb begin
        assert (count <= 3'(DEPTH));
        assert (full  == (count == 3'(DEPTH)));
        assert (empty == (count == 3'd0));
        assert (!(full && empty));
    end

    always_ff @(posedge clk) begin
        if (f_past_valid && rst_n) begin
            cover (full);
            cover (empty);
        end
    end
`endif
endmodule
"""

SBY_TEMPLATE = """[tasks]
bmc
prove

[options]
bmc: mode bmc
bmc: depth 12
prove: mode prove
prove: depth 12

[engines]
smtbmc z3

[script]
read -formal {sv_file}
prep -top xr_sync_fifo

[files]
{sv_file}
"""

COCOTB_TEST = """import collections
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge


@cocotb.test()
async def test_fifo_push_pop(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.wr_en.value = 0
    dut.rd_en.value = 0
    dut.wr_data.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)

    ref = collections.deque()
    assert int(dut.empty.value) == 1
    assert int(dut.full.value) == 0

    for val in [0x11, 0x22, 0x33, 0x44]:
        dut.wr_en.value = 1
        dut.wr_data.value = val
        ref.append(val)
        await RisingEdge(dut.clk)
    dut.wr_en.value = 0
    await RisingEdge(dut.clk)
    assert int(dut.full.value) == 1
    assert int(dut.count.value) == 4

    for _ in range(4):
        await ReadOnly()
        assert int(dut.empty.value) == 0
        expected = ref.popleft()
        assert int(dut.rd_data.value) == expected
        await RisingEdge(dut.clk)
        dut.rd_en.value = 1
        await RisingEdge(dut.clk)
        dut.rd_en.value = 0
    dut.rd_en.value = 0
    await RisingEdge(dut.clk)
    assert int(dut.empty.value) == 1
    assert int(dut.count.value) == 0
"""

COCOTB_MAKEFILE = """TOPLEVEL_LANG = verilog
VERILOG_SOURCES = $(PWD)/xr_sync_fifo.sv
TOPLEVEL = xr_sync_fifo
COCOTB_TEST_MODULES = test_fifo
SIM ?= icarus
ifeq ($(SIM),verilator)
EXTRA_ARGS += --coverage -Wno-fatal
endif
include $(shell cocotb-config --makefiles)/Makefile.sim
"""


def run_cmd(cmd, cwd, expect_fail=False):
    print(f"$ {' '.join(cmd)}")
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if res.stdout:
        print(res.stdout.rstrip())
    if res.stderr:
        print(res.stderr.rstrip(), file=sys.stderr)
    if expect_fail:
        if res.returncode == 0:
            raise AssertionError(f"Expected failure but got rc=0: {' '.join(cmd)}")
    elif res.returncode != 0:
        raise AssertionError(f"Command failed rc={res.returncode}: {' '.join(cmd)}")
    return res


def require_tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"Required EDA tool '{name}' not found in PATH")
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--formal-only", action="store_true")
    args = ap.parse_args()
    in_ci = os.environ.get("CI", "").lower() == "true"
    with tempfile.TemporaryDirectory(prefix="xr_sv_eda_") as tmp:
        work = pathlib.Path(tmp)
        sv_good = work / "xr_sync_fifo.sv"
        sv_good.write_text(SV_GOOD, encoding="utf-8")

        # Mutated RTL: omit !full guard on do_wr so count can overflow DEPTH
        sv_bug = work / "xr_sync_fifo_bug.sv"
        sv_bug.write_text(
            SV_GOOD.replace("assign do_wr = wr_en && !full;", "assign do_wr = wr_en;"),
            encoding="utf-8",
        )

        if not args.formal_only:
            # 1. Verilator lint
            require_tool("verilator")
            run_cmd(["verilator", "--lint-only", "-Wall", str(sv_good)], work)

            # 2. Verible lint
            if shutil.which("verible-verilog-lint") or in_ci:
                require_tool("verible-verilog-lint")
                run_cmd(
                    [
                        "verible-verilog-lint",
                        "--rules=-explicit-parameter-storage-type,-parameter-name-style",
                        str(sv_good),
                    ],
                    work,
                )

        # 3. pyslang AST + elaboration check
        try:
            import pyslang  # type: ignore
        except ImportError:
            if in_ci:
                raise
            pyslang = None
        if pyslang is not None:
            tree = pyslang.syntax.SyntaxTree.fromFile(str(sv_good))
            comp = pyslang.ast.Compilation()
            comp.addSyntaxTree(tree)
            diags = [d for d in comp.getAllDiagnostics() if d.isError()]
            assert not diags, f"pyslang errors: {diags}"
            print("pyslang: OK (0 errors)")

        # 4. Yosys synthesis + check
        require_tool("yosys")
        run_cmd(
            [
                "yosys",
                "-q",
                "-p",
                f"read_verilog -sv -DFORMAL {sv_good}; prep -top xr_sync_fifo; check -assert",
            ],
            work,
        )

        # 5. SymbiYosys (bmc + prove) + negative mutation check
        require_tool("sby")
        (work / "fifo.sby").write_text(
            SBY_TEMPLATE.format(sv_file="xr_sync_fifo.sv"), encoding="utf-8"
        )
        run_cmd(["sby", "-f", "fifo.sby"], work)

        (work / "fifo_bug.sby").write_text(
            SBY_TEMPLATE.format(sv_file="xr_sync_fifo_bug.sv"), encoding="utf-8"
        )
        run_cmd(["sby", "-f", "fifo_bug.sby", "bmc"], work, expect_fail=True)
        print("SBY negative mutation check: caught overflow bug as expected")

        # 6. EBMC bounded model checking + negative mutation check
        if shutil.which("ebmc") or in_ci:
            require_tool("ebmc")
            run_cmd(
                ["ebmc", str(sv_good), "--top", "xr_sync_fifo", "--bound", "6", "-DFORMAL"],
                work,
            )
            run_cmd(
                ["ebmc", str(sv_bug), "--top", "xr_sync_fifo", "--bound", "6", "-DFORMAL"],
                work,
                expect_fail=True,
            )
            print("EBMC negative mutation check: caught overflow bug as expected")

        # 7. cocotb on Icarus + Verilator (with coverage + JUnit XML)
        if not args.formal_only and (shutil.which("cocotb-config") or in_ci):
            require_tool("cocotb-config")
            (work / "test_fifo.py").write_text(COCOTB_TEST, encoding="utf-8")
            (work / "Makefile").write_text(COCOTB_MAKEFILE, encoding="utf-8")
            for sim in ["icarus", "verilator"]:
                run_cmd(["make", "clean"], work)
                run_cmd(["make", f"SIM={sim}"], work)
                res_xml = work / "results.xml"
                assert res_xml.exists(), f"cocotb {sim} did not emit results.xml"
                root = ET.parse(res_xml).getroot()
                for ts in root.iter("testsuite"):
                    assert int(ts.attrib.get("failures", "0")) == 0
                    assert int(ts.attrib.get("errors", "0")) == 0
                if sim == "verilator":
                    cov_dat = work / "sim_build" / "coverage.dat"
                    if not cov_dat.exists():
                        cov_dat = work / "coverage.dat"
                    assert cov_dat.exists(), "Verilator coverage.dat missing"
                    run_cmd(["verilator_coverage", "--annotate", str(work / "cov_ann"), str(cov_dat)], work)
    print("sv_eda: ALL PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
