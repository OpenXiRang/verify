"""OpenXiRang v3 unbounded k-induction (mode prove), external protocol monitors, and yosys mutate score gate."""
from __future__ import annotations

import pathlib
import shutil
import subprocess
import tempfile

# 1. xrchan asMem single-beat passthrough + burst-rejection
ASMEM_DUT = r"""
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
    logic v_q, err_q;
    logic [3:0] id_q;
    logic [31:0] data_q;
    assign req_ready = 1'b1;
    assign rsp_valid = v_q;
    assign rsp_err   = err_q;
    assign rsp_id    = id_q;
    assign rsp_rdata = data_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            v_q <= 1'b0; err_q <= 1'b0; id_q <= 4'd0; data_q <= 32'd0;
        end else if (req_valid) begin
            v_q <= 1'b1; id_q <= req_id;
            if (req_len != 8'd0) begin
                err_q <= 1'b1; data_q <= 32'd0;
            end else begin
                err_q <= 1'b0; data_q <= {24'hA50000, req_addr};
            end
        end else begin
            v_q <= 1'b0; err_q <= 1'b0;
        end
    end
endmodule
"""

ASMEM_MON = r"""
module xr_asmem_monitor (
    input logic clk, input logic rst_n,
    input logic req_valid, input logic [7:0] req_addr, input logic [7:0] req_len, input logic [3:0] req_id
);
    logic req_ready, rsp_valid, rsp_err;
    logic [3:0] rsp_id;
    logic [31:0] rsp_rdata;
    xr_asmem_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && !$past(rst_n)) begin
            assert (!rsp_valid && !rsp_err);
        end
        if (f_past_valid && $past(rst_n)) begin
            assert (rsp_valid == $past(req_valid));
            if ($past(req_valid)) begin
                assert (rsp_id == $past(req_id));
                if ($past(req_len != 8'd0)) assert (rsp_err == 1'b1 && rsp_rdata == 32'd0);
                else assert (rsp_err == 1'b0 && rsp_rdata[7:0] == $past(req_addr));
            end else begin
                assert (!rsp_err);
            end
        end
    end
endmodule
"""

# 2. xrchan mkElasticCut no-drop & no-duplication
ELASTIC_DUT = r"""
module xr_elastic_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       in_valid,
    input  logic [7:0] in_data,
    output logic       in_ready,
    output logic       out_valid,
    output logic [7:0] out_data,
    input  logic       out_ready
);
    logic       full_q;
    logic [7:0] data_q;
    assign in_ready  = !full_q || out_ready;
    assign out_valid = full_q;
    assign out_data  = data_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            full_q <= 1'b0; data_q <= 8'd0;
        end else if (in_valid && in_ready) begin
            full_q <= 1'b1; data_q <= in_data;
        end else if (out_ready) begin
            full_q <= 1'b0;
        end
    end
endmodule
"""

ELASTIC_MON = r"""
module xr_elastic_monitor (
    input logic clk, input logic rst_n,
    input logic in_valid, input logic [7:0] in_data, input logic out_ready
);
    logic in_ready, out_valid;
    logic [7:0] out_data;
    xr_elastic_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(*) begin
        assert (in_ready == (!out_valid || out_ready));
    end
    always @(posedge clk) begin
        if (f_past_valid && !$past(rst_n)) begin
            assert (!out_valid);
        end
        if (f_past_valid && $past(rst_n)) begin
            if ($past(in_valid && in_ready)) begin
                assert (out_valid && out_data == $past(in_data));
            end else if ($past(out_valid && !out_ready)) begin
                assert (out_valid && out_data == $past(out_data));
            end else if ($past(out_valid && out_ready)) begin
                assert (!out_valid);
            end
        end
    end
endmodule
"""

# 3. xbar 2-master mutual-exclusion & no-spurious-grant arbiter
XBAR_DUT = r"""
module xr_xbar_arb_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic [1:0] req,
    output logic [1:0] gnt
);
    logic ptr_q;
    always_comb begin
        gnt = 2'b00;
        if (ptr_q == 1'b0) begin
            if (req[0]) gnt = 2'b01;
            else if (req[1]) gnt = 2'b10;
        end else begin
            if (req[1]) gnt = 2'b10;
            else if (req[0]) gnt = 2'b01;
        end
    end
    always_ff @(posedge clk) begin
        if (!rst_n) ptr_q <= 1'b0;
        else if (gnt == 2'b01) ptr_q <= 1'b1;
        else if (gnt == 2'b10) ptr_q <= 1'b0;
    end
endmodule
"""

XBAR_MON = r"""
module xr_xbar_arb_monitor (
    input logic clk, input logic rst_n, input logic [1:0] req
);
    logic [1:0] gnt;
    xr_xbar_arb_dut dut (.*);
    always @(*) begin
        assert ((gnt & (gnt - 2'd1)) == 2'b00); // mutual exclusion (one-hot0)
        assert ((gnt & ~req) == 2'b00);          // no spurious grant
        if (req != 2'b00) assert (gnt != 2'b00); // work-conserving
    end
endmodule
"""

# 4. ipsec single-cycle zeroize secret-clearing invariant
IPSEC_DUT = r"""
module xr_zeroize_dut (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        zeroize,
    input  logic        load_en,
    input  logic [31:0] key_in,
    output logic [31:0] key_out
);
    logic [31:0] key_q;
    assign key_out = key_q;
    always_ff @(posedge clk) begin
        if (!rst_n || zeroize) key_q <= 32'd0;
        else if (load_en) key_q <= key_in;
    end
endmodule
"""

IPSEC_MON = r"""
module xr_zeroize_monitor (
    input logic clk, input logic rst_n,
    input logic zeroize, input logic load_en, input logic [31:0] key_in
);
    logic [31:0] key_out;
    xr_zeroize_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && (!$past(rst_n) || $past(zeroize))) begin
            assert (key_out == 32'd0);
        end
    end
endmodule
"""

# 5. ipirq pending/claim consistency invariant
IPIRQ_DUT = r"""
module xr_irq_claim_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic [3:0] irq_set,
    input  logic       claim_en,
    output logic [3:0] pending,
    output logic [1:0] claim_id,
    output logic       claim_valid
);
    logic [3:0] pend_q;
    assign pending = pend_q;
    always_comb begin
        claim_valid = (pend_q != 4'b0000);
        if (pend_q[0]) claim_id = 2'd0;
        else if (pend_q[1]) claim_id = 2'd1;
        else if (pend_q[2]) claim_id = 2'd2;
        else claim_id = 2'd3;
    end
    always_ff @(posedge clk) begin
        if (!rst_n) pend_q <= 4'b0000;
        else begin
            logic [3:0] nxt;
            nxt = pend_q;
            if (claim_en && claim_valid) nxt[claim_id] = 1'b0;
            pend_q <= nxt | irq_set;
        end
    end
endmodule
"""

IPIRQ_MON = r"""
module xr_irq_claim_monitor (
    input logic clk, input logic rst_n, input logic [3:0] irq_set, input logic claim_en
);
    logic [3:0] pending;
    logic [1:0] claim_id;
    logic claim_valid;
    xr_irq_claim_dut dut (.*);
    always @(*) begin
        assert (claim_valid == (pending != 4'b0000));
        if (claim_valid) assert (pending[claim_id] == 1'b1);
    end
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && $past(rst_n) && $past(claim_en && claim_valid) && !$past(irq_set[claim_id])) begin
            assert (pending[$past(claim_id)] == 1'b0);
        end
    end
endmodule
"""

# 6. ipstorage dma XR-ORD-001 completion-before-IRQ ordering invariant
DMA_ORD_DUT = r"""
module xr_dma_ord_dut (
    input  logic clk,
    input  logic rst_n,
    input  logic issue_wr,
    input  logic wr_ack,
    input  logic done_req,
    output logic irq_done,
    output logic [3:0] inflight
);
    logic [3:0] cnt_q;
    logic       done_pending_q;
    assign inflight = cnt_q;
    assign irq_done = done_pending_q && (cnt_q == 4'd0);
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= 4'd0;
            done_pending_q <= 1'b0;
        end else begin
            case ({issue_wr && (cnt_q < 4'd15), wr_ack && (cnt_q > 4'd0)})
                2'b10: cnt_q <= cnt_q + 4'd1;
                2'b01: cnt_q <= cnt_q - 4'd1;
                default: cnt_q <= cnt_q;
            endcase
            if (done_req) done_pending_q <= 1'b1;
            else if (irq_done) done_pending_q <= 1'b0;
        end
    end
endmodule
"""

DMA_ORD_MON = r"""
module xr_dma_ord_monitor (
    input logic clk, input logic rst_n,
    input logic issue_wr, input logic wr_ack, input logic done_req
);
    logic irq_done;
    logic [3:0] inflight;
    xr_dma_ord_dut dut (.*);
    always @(*) begin
        if (irq_done) assert (inflight == 4'd0); // XR-ORD-001 strict fence
    end
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && !$past(rst_n)) begin
            assert (inflight == 4'd0 && !irq_done);
        end
        if (f_past_valid && $past(rst_n)) begin
            if ($past(issue_wr && inflight < 4'd15 && !wr_ack)) assert (inflight == $past(inflight) + 4'd1);
            if ($past(wr_ack && inflight > 4'd0 && !issue_wr)) assert (inflight == $past(inflight) - 4'd1);
            if ($past(done_req) && inflight == 4'd0) assert (irq_done);
        end
    end
endmodule
"""

SUITES = [
    ("xr_asmem", ASMEM_DUT, ASMEM_MON, "xr_asmem_dut", "xr_asmem_monitor"),
    ("xr_elastic", ELASTIC_DUT, ELASTIC_MON, "xr_elastic_dut", "xr_elastic_monitor"),
    ("xr_xbar_arb", XBAR_DUT, XBAR_MON, "xr_xbar_arb_dut", "xr_xbar_arb_monitor"),
    ("xr_zeroize", IPSEC_DUT, IPSEC_MON, "xr_zeroize_dut", "xr_zeroize_monitor"),
    ("xr_irq_claim", IPIRQ_DUT, IPIRQ_MON, "xr_irq_claim_dut", "xr_irq_claim_monitor"),
    ("xr_dma_ord", DMA_ORD_DUT, DMA_ORD_MON, "xr_dma_ord_dut", "xr_dma_ord_monitor"),
]


def run_cmd(cmd: list[str], cwd: pathlib.Path, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, check=check)


def main() -> int:
    work = pathlib.Path(tempfile.mkdtemp(prefix="oxr_v3_prove_"))
    try:
        total_muts = 0
        total_killed = 0
        for name, dut_sv, mon_sv, dut_top, mon_top in SUITES:
            sdir = work / name
            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / "dut.sv").write_text(dut_sv, encoding="utf-8")
            (sdir / "monitor.sv").write_text(mon_sv, encoding="utf-8")
            (sdir / "prove.sby").write_text(
                f"""[options]
mode prove
depth 10

[engines]
smtbmc bitwuzla

[script]
read -formal -sv dut.sv monitor.sv
prep -top {mon_top}

[files]
dut.sv
monitor.sv
""",
                encoding="utf-8",
            )
            res = run_cmd(["sby", "-f", "prove.sby"], cwd=sdir, check=False)
            if res.returncode != 0 or "DONE (PASS, rc=0)" not in res.stdout:
                print(res.stdout)
                print(res.stderr)
                raise SystemExit(f"FAIL: {name} unbounded mode prove did not pass")
            print(f"[v3-prove] PASS {name}: unbounded k-induction (DONE PASS rc=0)", flush=True)

            mut_ys = (
                f"read_verilog -sv -formal dut.sv; "
                f"hierarchy -top {dut_top}; proc; opt; "
                f"mutate -list 6 -seed 2026 -o mutants.txt {dut_top}"
            )
            mres = run_cmd(["yosys", "-q", "-p", mut_ys], cwd=sdir, check=False)
            if mres.returncode != 0 or not (sdir / "mutants.txt").is_file():
                raise SystemExit(f"FAIL: {name} yosys mutate failed")
            muts = [ln.strip() for ln in (sdir / "mutants.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
            killed = 0
            for idx, mut in enumerate(muts, 1):
                (sdir / f"mut_{idx}.sby").write_text(
                    f"""[options]
mode bmc
depth 8

[engines]
smtbmc bitwuzla

[script]
read -formal -sv dut.sv
hierarchy -top {dut_top}
proc
opt
{mut}
read -formal -sv monitor.sv
prep -top {mon_top}

[files]
dut.sv
monitor.sv
""",
                    encoding="utf-8",
                )
                r = run_cmd(["sby", "-f", f"mut_{idx}.sby"], cwd=sdir, check=False)
                if r.returncode != 0 and "DONE (FAIL" in r.stdout:
                    killed += 1
            total_muts += len(muts)
            total_killed += killed
            print(f"[v3-prove] {name} mutate kill score: {killed}/{len(muts)}", flush=True)
            if killed == 0:
                raise SystemExit(f"FAIL: {name} 0 mutants killed — properties may be vacuous!")

        print(f"[v3-prove] TOTAL: {len(SUITES)}/{len(SUITES)} mode prove PASS | mutate kill: {total_killed}/{total_muts}", flush=True)
        print("FORMAL_V3_PROVE_PASS", flush=True)
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
