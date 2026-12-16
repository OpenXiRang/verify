#!/usr/bin/env python3
"""Bluespec verification: bsc -sim + strict FAIL guard + Verilator cross-sim + Yosys equiv."""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

BSV_SRC = """package XrBsvAccum;

interface AccumIfc;
    method Action step(Bit#(8) x);
    method Bit#(8) value();
endinterface

(* synthesize *)
module mkXrBsvAccum(AccumIfc);
    Reg#(Bit#(8)) acc <- mkReg(0);
    method Action step(Bit#(8) x);
        acc <= acc + x;
    endmethod
    method Bit#(8) value();
        return acc;
    endmethod
endmodule

(* synthesize *)
module mkTb(Empty);
    AccumIfc dut <- mkXrBsvAccum;
    Reg#(Bit#(4)) cyc <- mkReg(0);

    rule tick;
        if (cyc < 4) begin
            dut.step(8'h11);
            $display("CYC=%0d VAL=%02x", cyc, dut.value());
        end else if (cyc == 4) begin
            $display("CYC=%0d VAL=%02x", cyc, dut.value());
            if (dut.value() != 8'h44) begin
                $display("FAIL: expected 44 got %02x", dut.value());
                $finish(1);
            end
            $display("PASS");
            $finish(0);
        end
        cyc <= cyc + 1;
    endrule
endmodule

(* synthesize *)
module mkTbSilentFail(Empty);
    rule r;
        $display("FAIL: intentional silent exit0 check");
        $finish(0);
    endrule
endmodule

endpackage
"""

VERILATOR_CPP = """#include "VXrBsvAccum.h"
#include "verilated.h"
#include <cstdio>

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    VXrBsvAccum* dut = new VXrBsvAccum;
    dut->CLK = 0;
    dut->RST_N = 0;
    dut->EN_step = 0;
    dut->step_x = 0;
    for (int i = 0; i < 4; ++i) { dut->CLK ^= 1; dut->eval(); }
    dut->RST_N = 1;
    dut->CLK = 0; dut->eval();

    for (int cyc = 0; cyc <= 4; ++cyc) {
        std::printf("CYC=%d VAL=%02x\\n", cyc, (unsigned)dut->value);
        if (cyc < 4) {
            dut->EN_step = 1;
            dut->step_x = 0x11;
        } else {
            dut->EN_step = 0;
        }
        dut->CLK = 1; dut->eval();
        dut->CLK = 0; dut->eval();
    }
    delete dut;
    return 0;
}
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


def run_bluesim_checked(exe: pathlib.Path, cwd: pathlib.Path, env: dict) -> list[str]:
    r = run([str(exe)], cwd, env=env)
    combined = r.stdout + "\n" + r.stderr
    if re.search(r"\b(FAIL|ERROR)\b", combined, re.IGNORECASE):
        raise AssertionError(f"Bluesim output contained FAIL/ERROR:\n{combined}")
    return [line.strip() for line in r.stdout.splitlines() if line.startswith("CYC=")]


def main() -> int:
    if not shutil.which("bsc"):
        raise RuntimeError("bsc not found in PATH")
    if not shutil.which("verilator"):
        raise RuntimeError("verilator not found in PATH")
    if not shutil.which("yosys"):
        raise RuntimeError("yosys not found in PATH")

    env = os.environ.copy()
    env.pop("GHCRTS", None)

    with tempfile.TemporaryDirectory(prefix="xr_bsv_xsim_") as tmp:
        work = pathlib.Path(tmp)
        (work / "XrBsvAccum.bsv").write_text(BSV_SRC, encoding="utf-8")

        # 1. Bluesim pass + strict FAIL/exit guard
        run(["bsc", "-sim", "-g", "mkTb", "-u", "XrBsvAccum.bsv"], work, env=env)
        run(["bsc", "-sim", "-e", "mkTb", "-o", "sim_tb"], work, env=env)
        bsv_lines = run_bluesim_checked(work / "sim_tb", work, env=env)
        assert len(bsv_lines) == 5, f"Unexpected Bluesim trace: {bsv_lines}"

        # 2. Negative silent-pass test (FAIL string with exit 0 MUST be caught)
        run(["bsc", "-sim", "-g", "mkTbSilentFail", "-u", "XrBsvAccum.bsv"], work, env=env)
        run(["bsc", "-sim", "-e", "mkTbSilentFail", "-o", "sim_fail"], work, env=env)
        caught = False
        try:
            run_bluesim_checked(work / "sim_fail", work, env=env)
        except AssertionError:
            caught = True
        assert caught, "Silent-pass FAIL guard failed to catch FAIL output"
        print("Bluesim FAIL guard: caught silent exit-0 FAIL as expected")

        # 3. bsc -verilog + Verilator cycle-exact cross-sim
        vdir = work / "vout"
        vdir.mkdir()
        run(["bsc", "-verilog", "-vdir", str(vdir), "-g", "mkXrBsvAccum", "-u", "XrBsvAccum.bsv"], work, env=env)
        v_file = vdir / "mkXrBsvAccum.v"
        assert v_file.exists(), "bsc -verilog did not emit mkXrBsvAccum.v"
        (work / "sim_main.cpp").write_text(VERILATOR_CPP, encoding="utf-8")
        run(
            [
                "verilator",
                "--cc",
                "--exe",
                "--build",
                "-j",
                "2",
                "--top-module",
                "mkXrBsvAccum",
                "--prefix",
                "VXrBsvAccum",
                str(v_file),
                str(work / "sim_main.cpp"),
            ],
            work,
            env=env,
        )
        v_res = run([str(work / "obj_dir/VXrBsvAccum")], work, env=env)
        ver_lines = [line.strip() for line in v_res.stdout.splitlines() if line.startswith("CYC=")]
        assert ver_lines == bsv_lines, f"Bluesim vs Verilator mismatch:\n{bsv_lines}\nvs\n{ver_lines}"
        print("Cross-sim Bluesim == Verilator: EXACT MATCH")

        # 4. Yosys synthesis + self-equivalence check
        run(
            [
                "yosys",
                "-q",
                "-p",
                f"read_verilog {v_file}; prep -top mkXrBsvAccum; opt; check; design -stash gold; "
                f"read_verilog {v_file}; prep -top mkXrBsvAccum; design -stash gate; "
                "design -reset; design -copy-from gold -as gold mkXrBsvAccum; "
                "design -copy-from gate -as gate mkXrBsvAccum; "
                "equiv_make gold gate equiv; prep -top equiv; equiv_induct; equiv_status -assert",
            ],
            work,
            env=env,
        )
        print("Yosys equiv_induct: PASSED")

    print("bluespec_xsim: ALL PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
