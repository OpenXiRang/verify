#!/usr/bin/env python3
"""MLVP verification suite: XS-MLVP/picker + pytoffee + toffee-test + funcov + UCAgent."""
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

TEST_ALU_PY = """import toffee
import toffee.funcov as fc
import toffee_test
from picker_out_alu import DUTxr_alu_dut


class AluBundle(toffee.Bundle):
    rst_n, valid_in, op, a, b, valid_out, y = toffee.Signals(7)


def alu_ref(op: int, a: int, b: int) -> int:
    if op == 0:
        return (a + b) & 0xFFFFFFFF
    if op == 1:
        return (a - b) & 0xFFFFFFFF
    if op == 2:
        return (a & b) & 0xFFFFFFFF
    return (a ^ b) & 0xFFFFFFFF


class AluAgent(toffee.Agent):
    def __init__(self, bundle: AluBundle):
        super().__init__(bundle)

    @toffee.driver_method()
    async def exec_op(self, op: int, a: int, b: int):
        self.bundle.valid_in.value = 1
        self.bundle.op.value = op
        self.bundle.a.value = a
        self.bundle.b.value = b
        await self.bundle.step()
        self.bundle.valid_in.value = 0
        await self.bundle.step()
        return int(self.bundle.valid_out.value), int(self.bundle.y.value)


class AluEnv(toffee.Env):
    def __init__(self, dut):
        super().__init__()
        self.bundle = AluBundle.from_prefix("").bind(dut)
        self.agent = AluAgent(self.bundle)


def alu_cover_group(dut):
    cov = fc.CovGroup("alu_ops")
    for op_id, name in [(0, "ADD"), (1, "SUB"), (2, "AND"), (3, "XOR")]:
        cov.add_cover_point(
            dut.op,
            {name: fc.Eq(op_id)},
            name=f"op_{name}",
        )
    return cov


@toffee_test.fixture
async def alu_env(toffee_request: toffee_test.ToffeeRequest):
    dut = toffee_request.create_dut(DUTxr_alu_dut, "clk")
    toffee_request.add_cov_groups(alu_cover_group(dut))
    toffee.start_clock(dut)
    env = AluEnv(dut)
    env.bundle.rst_n.value = 0
    env.bundle.valid_in.value = 0
    await env.bundle.step(2)
    env.bundle.rst_n.value = 1
    await env.bundle.step()
    return env


@toffee_test.testcase
async def test_alu_all_ops(alu_env: AluEnv):
    vectors = [
        (0, 0x12345678, 0x00000001),
        (1, 0x80000000, 0x00000001),
        (2, 0xF0F0F0F0, 0x0FF00FF0),
        (3, 0xAAAAAAAA, 0x55555555),
    ]
    for op, a, b in vectors:
        v_out, y = await alu_env.agent.exec_op(op, a, b)
        assert v_out == 1
        assert y == alu_ref(op, a, b)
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
                "DUTxr_alu_dut",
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
                "--toffee-report",
                f"--junitxml={junit_path}",
                "test_alu.py",
            ],
            work,
        )
        assert junit_path.exists(), "MLVP pytest did not produce JUnit XML"
        root = ET.parse(junit_path).getroot()
        for ts in root.iter("testsuite"):
            assert int(ts.attrib.get("failures", "0")) == 0
            assert int(ts.attrib.get("errors", "0")) == 0

        fsts = list(work.rglob("*.fst"))
        assert fsts and fsts[0].stat().st_size > 0, "wave.fst missing or empty"

        if shutil.which("ucagent") or in_ci:
            run([sys.executable, "-c", "import ucagent; print('UCAgent:', ucagent.__file__)"], work)

    print("mlvp: ALL PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
