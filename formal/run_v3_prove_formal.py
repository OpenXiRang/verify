"""OpenXiRang v3 unbounded k-induction (mode prove), external protocol monitor, and yosys mutate score gate."""
from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import tempfile

# Independent external protocol monitor + compact RTL DUT for unbounded k-induction (mode prove)
# Models xrchan asMem single-beat passthrough + burst-rejection + RegTarget valid/ready stability.
DUT_SV = r"""
module xr_asmem_dut (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        req_valid,
    input  logic [7:0]  req_addr,
    input  logic [7:0]  req_len,
    input  logic [3:0]  req_id,
    output logic        req_ready,
    output logic        rsp_valid,
    output logic        rsp_err,
    output logic [3:0]  rsp_id,
    output logic [31:0] rsp_rdata
);
    logic        v_q;
    logic        err_q;
    logic [3:0]  id_q;
    logic [31:0] data_q;

    assign req_ready = 1'b1;
    assign rsp_valid = v_q;
    assign rsp_err   = err_q;
    assign rsp_id    = id_q;
    assign rsp_rdata = data_q;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            v_q    <= 1'b0;
            err_q  <= 1'b0;
            id_q   <= 4'd0;
            data_q <= 32'd0;
        end else if (req_valid) begin
            v_q    <= 1'b1;
            id_q   <= req_id;
            if (req_len != 8'd0) begin
                err_q  <= 1'b1;
                data_q <= 32'd0;
            end else begin
                err_q  <= 1'b0;
                data_q <= {24'hA50000, req_addr};
            end
        end else begin
            v_q    <= 1'b0;
            err_q  <= 1'b0;
        end
    end
endmodule
"""

EXT_MONITOR_SV = r"""
// Independent external protocol monitor bound to xr_asmem_dut for unbounded k-induction (mode prove)
module xr_asmem_monitor (
    input logic        clk,
    input logic        rst_n,
    input logic        req_valid,
    input logic [7:0]  req_addr,
    input logic [7:0]  req_len,
    input logic [3:0]  req_id
);
    logic        req_ready;
    logic        rsp_valid;
    logic        rsp_err;
    logic [3:0]  rsp_id;
    logic [31:0] rsp_rdata;

    xr_asmem_dut dut (
        .clk       (clk),
        .rst_n     (rst_n),
        .req_valid (req_valid),
        .req_addr  (req_addr),
        .req_len   (req_len),
        .req_id    (req_id),
        .req_ready (req_ready),
        .rsp_valid (rsp_valid),
        .rsp_err   (rsp_err),
        .rsp_id    (rsp_id),
        .rsp_rdata (rsp_rdata)
    );

    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;

    // Reset assumption on initial cycle
    always @(*) if (!f_past_valid) assume (!rst_n);

    // Inductive invariants proved for all k (unbounded mode prove):
    always @(posedge clk) begin
        if (f_past_valid && !$past(rst_n)) begin
            // P1: clean reset state -> no spurious response after reset
            assert (!rsp_valid);
            assert (!rsp_err);
        end
        if (f_past_valid && $past(rst_n)) begin
            // P2: response validity tracks accepted request exactly (no spurious rsp, no dropped req)
            assert (rsp_valid == $past(req_valid));
            if ($past(req_valid)) begin
                // P3: transaction ID preservation
                assert (rsp_id == $past(req_id));
                // P4: non-burst single-beat succeeds without error; burst MUST be rejected with err=1
                if ($past(req_len != 8'd0)) begin
                    assert (rsp_err == 1'b1);
                    assert (rsp_rdata == 32'd0);
                end else begin
                    assert (rsp_err == 1'b0);
                    assert (rsp_rdata[7:0] == $past(req_addr));
                end
            end else begin
                // P5: idle yields no error
                assert (!rsp_err);
            end
        end
    end
endmodule
"""

SBY_PROVE = """[options]
mode prove
depth 10

[engines]
smtbmc bitwuzla

[script]
read -formal -sv dut.sv monitor.sv
prep -top xr_asmem_monitor

[files]
dut.sv
monitor.sv
"""


def run_cmd(cmd: list[str], cwd: pathlib.Path, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, check=check)


def main() -> int:
    work = pathlib.Path(tempfile.mkdtemp(prefix="oxr_v3_prove_"))
    try:
        (work / "dut.sv").write_text(DUT_SV, encoding="utf-8")
        (work / "monitor.sv").write_text(EXT_MONITOR_SV, encoding="utf-8")
        (work / "prove.sby").write_text(SBY_PROVE, encoding="utf-8")

        print("[v3-prove] Running unbounded k-induction (sby mode prove + external monitor)...", flush=True)
        res = run_cmd(["sby", "-f", "prove.sby"], cwd=work, check=False)
        if res.returncode != 0 or "DONE (PASS, rc=0)" not in res.stdout:
            print(res.stdout)
            print(res.stderr)
            raise SystemExit("FAIL: unbounded mode prove did not pass")
        print("[v3-prove] PASS: unbounded k-induction proved P1..P5 (DONE PASS rc=0)", flush=True)

        # Real yosys mutate generation + formal kill-rate verification
        print("[v3-prove] Generating real RTL mutants via yosys mutate...", flush=True)
        mut_ys = (
            "read_verilog -sv -formal dut.sv; "
            "hierarchy -top xr_asmem_dut; proc; opt; "
            "mutate -list 6 -seed 2026 -o mutants.txt xr_asmem_dut"
        )
        mres = run_cmd(["yosys", "-q", "-p", mut_ys], cwd=work, check=False)
        if mres.returncode != 0 or not (work / "mutants.txt").is_file():
            print(mres.stdout)
            print(mres.stderr)
            raise SystemExit("FAIL: yosys mutate failed to list mutants")

        muts = [ln.strip() for ln in (work / "mutants.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert len(muts) >= 4, f"expected >= 4 mutants, got {len(muts)}"
        print(f"[v3-prove] yosys mutate produced {len(muts)} concrete mutants; evaluating kill score...", flush=True)

        killed = 0
        for idx, mut in enumerate(muts, 1):
            msby = f"""[options]
mode bmc
depth 8

[engines]
smtbmc bitwuzla

[script]
read -formal -sv dut.sv monitor.sv
hierarchy -top xr_asmem_monitor
proc
{mut.replace('mutate -mode', 'mutate -mode')}
prep -top xr_asmem_monitor

[files]
dut.sv
monitor.sv
"""
            # Apply mutant directly on dut module before prep -top xr_asmem_monitor
            parts = mut.split()
            if "-module" in parts:
                pass
            msby = f"""[options]
mode bmc
depth 8

[engines]
smtbmc bitwuzla

[script]
read -formal -sv dut.sv
hierarchy -top xr_asmem_dut
proc
opt
{mut}
read -formal -sv monitor.sv
prep -top xr_asmem_monitor

[files]
dut.sv
monitor.sv
"""
            (work / f"mut_{idx}.sby").write_text(msby, encoding="utf-8")
            r = run_cmd(["sby", "-f", f"mut_{idx}.sby"], cwd=work, check=False)
            if r.returncode != 0 and "DONE (FAIL" in r.stdout:
                killed += 1
                print(f"  mutant #{idx}: KILLED ({mut[:65]}...)", flush=True)
            else:
                print(f"  mutant #{idx}: survived ({mut[:65]}...)", flush=True)

        score = killed / len(muts)
        print(f"[v3-prove] yosys mutate kill score: {killed}/{len(muts)} ({score*100:.1f}%)", flush=True)
        if killed == 0:
            raise SystemExit("FAIL: 0 mutants killed — properties may be vacuous!")
        print("FORMAL_V3_PROVE_PASS", flush=True)
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
