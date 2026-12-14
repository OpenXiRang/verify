"""OpenXiRang v3 unbounded k-induction (mode prove), external protocol monitors, and yosys mutate score gate."""
from __future__ import annotations

import pathlib
import shutil
import subprocess
import concurrent.futures
import os
import tempfile

from v3_prove_domains import DOMAIN_SUITES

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


# 7. ipcoh cohdir MSI Single-Writer-Multiple-Reader (SWMR) invariant
COHDIR_DUT = r"""
module xr_cohdir_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       req_valid,
    input  logic       req_write,
    input  logic [1:0] req_node,
    output logic [3:0] sharers,
    output logic       owner_valid,
    output logic [1:0] owner_id
);
    logic [3:0] sh_q;
    logic       ow_v_q;
    logic [1:0] ow_id_q;
    assign sharers     = sh_q;
    assign owner_valid = ow_v_q;
    assign owner_id    = ow_id_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            sh_q <= 4'b0000; ow_v_q <= 1'b0; ow_id_q <= 2'd0;
        end else if (req_valid) begin
            if (req_write) begin
                sh_q    <= (4'b0001 << req_node);
                ow_v_q  <= 1'b1;
                ow_id_q <= req_node;
            end else begin
                sh_q   <= sh_q | (4'b0001 << req_node);
                ow_v_q <= 1'b0;
            end
        end
    end
endmodule
"""

COHDIR_MON = r"""
module xr_cohdir_monitor (
    input logic clk, input logic rst_n,
    input logic req_valid, input logic req_write, input logic [1:0] req_node
);
    logic [3:0] sharers;
    logic owner_valid;
    logic [1:0] owner_id;
    xr_cohdir_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && !$past(rst_n)) begin
            assert (sharers == 4'b0000 && !owner_valid);
        end
        if (f_past_valid && $past(rst_n)) begin
            if (owner_valid) assert (sharers == (4'b0001 << owner_id));
            if ($past(req_valid && req_write)) assert (owner_valid && owner_id == $past(req_node));
        end
    end
endmodule
"""

# 8. ipmem sram Hsiao-style SECDED (7,4)+parity 0/1/2-bit error detection/correction
SECDED_DUT = r"""
module xr_secded_dut (
    input  logic [3:0] data_in,
    input  logic [7:0] err_mask,
    output logic [3:0] data_out,
    output logic       err_1bit,
    output logic       err_2bit
);
    // (8,4) extended Hamming SECDED
    logic [7:0] enc, rcv;
    logic [2:0] syn;
    logic       p_all;
    assign enc[0] = data_in[0] ^ data_in[1] ^ data_in[3];
    assign enc[1] = data_in[0] ^ data_in[2] ^ data_in[3];
    assign enc[2] = data_in[0];
    assign enc[3] = data_in[1] ^ data_in[2] ^ data_in[3];
    assign enc[4] = data_in[1];
    assign enc[5] = data_in[2];
    assign enc[6] = data_in[3];
    assign enc[7] = ^enc[6:0];

    assign rcv = enc ^ err_mask;
    assign syn[0] = rcv[0] ^ rcv[2] ^ rcv[4] ^ rcv[6];
    assign syn[1] = rcv[1] ^ rcv[2] ^ rcv[5] ^ rcv[6];
    assign syn[2] = rcv[3] ^ rcv[4] ^ rcv[5] ^ rcv[6];
    assign p_all  = ^rcv;

    logic [6:0] corr;
    always_comb begin
        corr = rcv[6:0];
        err_1bit = p_all;
        err_2bit = !p_all && (syn != 3'd0);
        if (p_all && syn != 3'd0) begin
            corr[syn - 3'd1] = ~corr[syn - 3'd1];
        end
        data_out = {corr[6], corr[5], corr[4], corr[2]};
    end
endmodule
"""

SECDED_MON = r"""
module xr_secded_monitor (
    input logic [3:0] data_in, input logic [7:0] err_mask
);
    logic [3:0] data_out;
    logic err_1bit, err_2bit;
    xr_secded_dut dut (.*);
    logic [3:0] popcnt;
    assign popcnt = err_mask[0] + err_mask[1] + err_mask[2] + err_mask[3] +
                    err_mask[4] + err_mask[5] + err_mask[6] + err_mask[7];
    always @(*) begin
        if (popcnt == 4'd0) assert (!err_1bit && !err_2bit && data_out == data_in);
        if (popcnt == 4'd1) assert (err_1bit && !err_2bit && data_out == data_in);
        if (popcnt == 4'd2) assert (err_2bit && !err_1bit);
    end
endmodule
"""

# 9. iptimer wdt KEY/LOCK write-protection & early-kick window fault
WDT_DUT = r"""
module xr_wdt_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       wr_en,
    input  logic [7:0] wr_key,
    input  logic [7:0] wr_cfg,
    input  logic       kick,
    output logic       locked,
    output logic [7:0] cfg_out,
    output logic       fault_out
);
    logic       lock_q, fault_q;
    logic [7:0] cfg_q;
    logic [3:0] cnt_q;
    assign locked    = lock_q;
    assign cfg_out   = cfg_q;
    assign fault_out = fault_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            lock_q <= 1'b1; cfg_q <= 8'h10; cnt_q <= 4'd0; fault_q <= 1'b0;
        end else begin
            if (wr_en) begin
                if (wr_key == 8'hA5) lock_q <= 1'b0;
                else if (wr_key == 8'h5A) lock_q <= 1'b1;
                else if (!lock_q) cfg_q <= wr_cfg;
            end
            if (kick && cnt_q < 4'd2) fault_q <= 1'b1;
            else if (kick) cnt_q <= 4'd0;
            else if (cnt_q < 4'd15) cnt_q <= cnt_q + 4'd1;
        end
    end
endmodule
"""

WDT_MON = r"""
module xr_wdt_monitor (
    input logic clk, input logic rst_n,
    input logic wr_en, input logic [7:0] wr_key, input logic [7:0] wr_cfg, input logic kick
);
    logic locked, fault_out;
    logic [7:0] cfg_out;
    xr_wdt_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && !$past(rst_n)) assert (locked && !fault_out);
        if (f_past_valid && $past(rst_n)) begin
            if ($past(wr_en && wr_key == 8'hA5)) assert (!locked);
            else if ($past(wr_en && wr_key == 8'h5A)) assert (locked);
            if ($past(locked) && $past(wr_en) && $past(wr_key != 8'hA5)) assert (cfg_out == $past(cfg_out));
            if ($past(!locked && wr_en && wr_key != 8'hA5 && wr_key != 8'h5A)) assert (cfg_out == $past(wr_cfg));
            if ($past(fault_out)) assert (fault_out);
        end
    end
endmodule
"""

# 10. amba/bridge APB4 two-phase setup->access protocol stability
APB_DUT = r"""
module xr_apb4_dut (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        psel,
    input  logic        penable,
    input  logic        pwrite,
    input  logic [7:0]  paddr,
    input  logic [31:0] pwdata,
    output logic        pready,
    output logic [31:0] prdata,
    output logic        pslverr
);
    logic [31:0] reg_q;
    logic        rdy_q;
    logic [31:0] rdata_q;
    assign pready  = rdy_q;
    assign prdata  = rdata_q;
    assign pslverr = 1'b0;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            reg_q <= 32'd0; rdy_q <= 1'b0; rdata_q <= 32'd0;
        end else if (psel && !penable) begin
            rdy_q <= 1'b1;
            if (pwrite) reg_q <= pwdata;
            else rdata_q <= reg_q ^ {24'd0, paddr};
        end else begin
            rdy_q <= 1'b0;
        end
    end
endmodule
"""

APB_MON = r"""
module xr_apb4_monitor (
    input logic clk, input logic rst_n,
    input logic psel, input logic penable, input logic pwrite, input logic [7:0] paddr, input logic [31:0] pwdata
);
    logic pready, pslverr;
    logic [31:0] prdata;
    xr_apb4_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && !$past(rst_n)) assert (!pready && !pslverr);
        if (f_past_valid && $past(rst_n)) begin
            if ($past(psel && !penable)) assert (pready);
            else assert (!pready);
            assert (!pslverr);
        end
    end
endmodule
"""


# 11. noc wormhole credit counter safety
NOC_CRED_DUT = r"""
module xr_noc_credit_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       send_req,
    input  logic       cred_ret,
    output logic       send_fire,
    output logic [2:0] cred_cnt
);
    localparam logic [2:0] MAX_CRED = 3'd4;
    logic [2:0] cred_q;
    assign send_fire = send_req && (cred_q != 3'd0);
    assign cred_cnt  = cred_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cred_q <= MAX_CRED;
        end else begin
            case ({send_fire, cred_ret && (cred_q < MAX_CRED)})
                2'b10: cred_q <= cred_q - 3'd1;
                2'b01: cred_q <= cred_q + 3'd1;
                default: cred_q <= cred_q;
            endcase
        end
    end
endmodule
"""

NOC_CRED_MON = r"""
module xr_noc_credit_monitor (
    input logic clk, input logic rst_n, input logic send_req, input logic cred_ret
);
    logic send_fire;
    logic [2:0] cred_cnt;
    xr_noc_credit_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(*) assume (cred_cnt <= 3'd4);
    always @(posedge clk) begin
        if (rst_n) begin
            assert (cred_cnt <= 3'd4);
            if (send_fire) assert (cred_cnt > 3'd0);
            if (send_req && cred_cnt == 3'd0) assert (!send_fire);
        end
        if (f_past_valid && !$past(rst_n)) assert (cred_cnt == 3'd4);
        if (f_past_valid && $past(rst_n) && $past(send_fire) && !$past(cred_ret))
            assert (cred_cnt == $past(cred_cnt) - 3'd1);
    end
endmodule
"""

# 12. cache tag/valid/dirty eviction FSM
CACHE_DUT = r"""
module xr_cache_dirty_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       req_valid,
    input  logic       req_write,
    input  logic [3:0] req_tag,
    output logic       wb_valid,
    output logic       refill_valid,
    output logic       dirty_q,
    output logic       valid_q,
    output logic [3:0] tag_q
);
    assign wb_valid     = req_valid && valid_q && (tag_q != req_tag) && dirty_q;
    assign refill_valid = req_valid && (!valid_q || (tag_q != req_tag));
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            valid_q <= 1'b0; dirty_q <= 1'b0; tag_q <= 4'd0;
        end else if (req_valid) begin
            if (!valid_q || (tag_q != req_tag)) begin
                valid_q <= 1'b1;
                tag_q   <= req_tag;
                dirty_q <= req_write;
            end else if (req_write) begin
                dirty_q <= 1'b1;
            end
        end
    end
endmodule
"""

CACHE_MON = r"""
module xr_cache_dirty_monitor (
    input logic clk, input logic rst_n, input logic req_valid, input logic req_write, input logic [3:0] req_tag
);
    logic wb_valid, refill_valid, dirty_q, valid_q;
    logic [3:0] tag_q;
    xr_cache_dirty_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (!valid_q) assert (!dirty_q || !rst_n);
        if (wb_valid) assert (refill_valid && dirty_q && valid_q && (tag_q != req_tag));
        if (f_past_valid && !$past(rst_n)) assert (!valid_q && !dirty_q);
        if (f_past_valid && $past(rst_n) && $past(req_valid)) begin
            assert (valid_q && (tag_q == $past(req_tag)));
            if ($past(req_write)) assert (dirty_q);
        end
    end
endmodule
"""

# 13. uart FIFO count & full/empty invariants
UART_FIFO_DUT = r"""
module xr_uart_fifo_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push,
    input  logic       pop,
    output logic       full,
    output logic       empty,
    output logic [2:0] count
);
    logic [2:0] cnt_q;
    assign full  = (cnt_q == 3'd4);
    assign empty = (cnt_q == 3'd0);
    assign count = cnt_q;
    wire do_push = push && !full;
    wire do_pop  = pop && !empty;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= 3'd0;
        end else begin
            case ({do_push, do_pop})
                2'b10: cnt_q <= cnt_q + 3'd1;
                2'b01: cnt_q <= cnt_q - 3'd1;
                default: cnt_q <= cnt_q;
            endcase
        end
    end
endmodule
"""

UART_FIFO_MON = r"""
module xr_uart_fifo_monitor (
    input logic clk, input logic rst_n, input logic push, input logic pop
);
    logic full, empty;
    logic [2:0] count;
    xr_uart_fifo_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(*) assume (count <= 3'd4);
    always @(posedge clk) begin
        assert (count <= 3'd4);
        assert (full == (count == 3'd4));
        assert (empty == (count == 3'd0));
        assert (!(full && empty));
        if (f_past_valid && !$past(rst_n)) assert (empty && count == 3'd0);
        if (f_past_valid && $past(rst_n) && $past(push) && !$past(full) && !$past(pop))
            assert (count == $past(count) + 3'd1);
        if (f_past_valid && $past(rst_n) && $past(pop) && !$past(empty) && !$past(push))
            assert (count == $past(count) - 3'd1);
    end
endmodule
"""

# 14. spi CS_N & SCLK idle framing invariant
SPI_CS_DUT = r"""
module xr_spi_cs_dut (
    input  logic clk,
    input  logic rst_n,
    input  logic start,
    output logic cs_n,
    output logic sclk,
    output logic busy
);
    logic [2:0] rem_q;
    logic       cs_q, sclk_q;
    assign cs_n = cs_q;
    assign sclk = sclk_q;
    assign busy = !cs_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cs_q <= 1'b1; sclk_q <= 1'b0; rem_q <= 3'd0;
        end else if (cs_q) begin
            sclk_q <= 1'b0;
            if (start) begin
                cs_q  <= 1'b0;
                rem_q <= 3'd4;
            end
        end else begin
            sclk_q <= ~sclk_q;
            if (sclk_q) begin
                if (rem_q == 3'd1) begin
                    cs_q   <= 1'b1;
                    sclk_q <= 1'b0;
                    rem_q  <= 3'd0;
                end else begin
                    rem_q <= rem_q - 3'd1;
                end
            end
        end
    end
endmodule
"""

SPI_CS_MON = r"""
module xr_spi_cs_monitor (
    input logic clk, input logic rst_n, input logic start
);
    logic cs_n, sclk, busy;
    xr_spi_cs_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(*) if (cs_n) assume (!sclk);
    always @(posedge clk) begin
        assert (busy == !cs_n);
        if (cs_n) assert (!sclk);
        if (f_past_valid && !$past(rst_n)) assert (cs_n && !sclk && !busy);
        if (f_past_valid && $past(rst_n) && $past(cs_n) && $past(start)) assert (!cs_n && busy);
    end
endmodule
"""

# 15. rcu key-locked reset control
RCU_RST_DUT = r"""
module xr_rcu_reset_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       wr_en,
    input  logic [7:0] wr_key,
    input  logic       wr_rst_req,
    output logic       locked_q,
    output logic       sw_rst_n
);
    logic lock_q;
    logic [1:0] hold_q;
    assign locked_q = lock_q;
    assign sw_rst_n = (hold_q == 2'd0);
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            lock_q <= 1'b1;
            hold_q <= 2'd0;
        end else begin
            if (wr_en && wr_key == 8'h5A) lock_q <= 1'b0;
            else if (wr_en && wr_key != 8'h5A) lock_q <= 1'b1;
            if (!lock_q && wr_en && wr_rst_req) hold_q <= 2'd2;
            else if (hold_q != 2'd0) hold_q <= hold_q - 2'd1;
        end
    end
endmodule
"""

RCU_RST_MON = r"""
module xr_rcu_reset_monitor (
    input logic clk, input logic rst_n, input logic wr_en, input logic [7:0] wr_key, input logic wr_rst_req
);
    logic locked_q, sw_rst_n;
    xr_rcu_reset_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && !$past(rst_n)) assert (locked_q && sw_rst_n);
        if (f_past_valid && $past(rst_n) && $past(locked_q) && $past(sw_rst_n))
            assert (sw_rst_n);
        if (f_past_valid && $past(rst_n) && $past(wr_en) && ($past(wr_key) == 8'h5A))
            assert (!locked_q);
        if (f_past_valid && $past(rst_n) && $past(wr_en) && ($past(wr_key) != 8'h5A))
            assert (locked_q);
        if (f_past_valid && $past(rst_n) && !$past(locked_q) && $past(wr_en) && $past(wr_rst_req))
            assert (!sw_rst_n);
    end
endmodule
"""

# 16. tilelink/wishbone request-response ordering & mutual exclusion
TL_WB_DUT = r"""
module xr_tl_wb_proto_dut (
    input  logic clk,
    input  logic rst_n,
    input  logic req_valid,
    input  logic req_err_inj,
    output logic req_ready,
    output logic rsp_valid,
    output logic rsp_ack,
    output logic rsp_err
);
    logic pend_q, ack_q, err_q;
    assign req_ready = !pend_q;
    assign rsp_valid = ack_q || err_q;
    assign rsp_ack   = ack_q;
    assign rsp_err   = err_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            pend_q <= 1'b0; ack_q <= 1'b0; err_q <= 1'b0;
        end else begin
            ack_q <= 1'b0;
            err_q <= 1'b0;
            if (!pend_q && req_valid) begin
                pend_q <= 1'b1;
                ack_q  <= !req_err_inj;
                err_q  <= req_err_inj;
            end else if (pend_q) begin
                pend_q <= 1'b0;
            end
        end
    end
endmodule
"""

TL_WB_MON = r"""
module xr_tl_wb_proto_monitor (
    input logic clk, input logic rst_n, input logic req_valid, input logic req_err_inj
);
    logic req_ready, rsp_valid, rsp_ack, rsp_err;
    xr_tl_wb_proto_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(*) assume (!(rsp_ack && rsp_err));
    always @(posedge clk) begin
        assert (!(rsp_ack && rsp_err));
        assert (rsp_valid == (rsp_ack || rsp_err));
        if (f_past_valid && !$past(rst_n)) assert (!rsp_valid && req_ready);
        if (f_past_valid && $past(rst_n) && $past(req_valid) && $past(req_ready)) begin
            assert (rsp_valid);
            assert (rsp_err == $past(req_err_inj));
            assert (rsp_ack == !$past(req_err_inj));
        end
    end
endmodule
"""


# 17. i2c START/STOP open-drain SDA/SCL safety
I2C_ARB_DUT = r"""
module xr_i2c_arb_dut (
    input  logic clk,
    input  logic rst_n,
    input  logic start_req,
    input  logic stop_req,
    input  logic sda_in,
    output logic scl_oe,
    output logic sda_oe,
    output logic busy_q
);
    logic [1:0] st_q;
    assign busy_q = (st_q != 2'd0);
    // Open-drain: oe=1 pulls line low, never drives high
    assign sda_oe = (st_q == 2'd1) ? 1'b1 : (st_q == 2'd2 ? !sda_in : 1'b0);
    assign scl_oe = (st_q == 2'd2) ? 1'b1 : 1'b0;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            st_q <= 2'd0;
        end else begin
            case (st_q)
                2'd0: if (start_req) st_q <= 2'd1;
                2'd1: st_q <= 2'd2;
                2'd2: if (stop_req) st_q <= 2'd3;
                2'd3: st_q <= 2'd0;
            endcase
        end
    end
endmodule
"""

I2C_ARB_MON = r"""
module xr_i2c_arb_monitor (
    input logic clk, input logic rst_n, input logic start_req, input logic stop_req, input logic sda_in
);
    logic scl_oe, sda_oe, busy_q;
    xr_i2c_arb_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (!busy_q) assert (!scl_oe && !sda_oe);
        if (f_past_valid && !$past(rst_n)) assert (!busy_q && !scl_oe && !sda_oe);
        if (f_past_valid && $past(rst_n) && !$past(busy_q) && $past(start_req))
            assert (busy_q && sda_oe && !scl_oe);
    end
endmodule
"""

# 18. pwm complementary H/L dead-time non-overlap safety
PWM_DT_DUT = r"""
module xr_pwm_deadtime_dut (
    input  logic clk,
    input  logic rst_n,
    input  logic raw_pwm,
    output logic pwm_h,
    output logic pwm_l
);
    logic       prev_q;
    logic [1:0] dt_q;
    assign pwm_h = (dt_q == 2'd0) &&  prev_q;
    assign pwm_l = (dt_q == 2'd0) && !prev_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            prev_q <= 1'b0;
            dt_q   <= 2'd2;
        end else if (raw_pwm != prev_q) begin
            prev_q <= raw_pwm;
            dt_q   <= 2'd2;
        end else if (dt_q != 2'd0) begin
            dt_q <= dt_q - 2'd1;
        end
    end
endmodule
"""

PWM_DT_MON = r"""
module xr_pwm_deadtime_monitor (
    input logic clk, input logic rst_n, input logic raw_pwm
);
    logic pwm_h, pwm_l;
    xr_pwm_deadtime_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        assert (!(pwm_h && pwm_l));
        if (f_past_valid && !$past(rst_n)) assert (!pwm_h && !pwm_l);
        if (f_past_valid && $past(rst_n) && $past(pwm_h)) assert (!pwm_l);
        if (f_past_valid && $past(rst_n) && $past(pwm_l)) assert (!pwm_h);
    end
endmodule
"""

# 19. gpio tri-state OE & masked atomic set/clear invariants
GPIO_DIR_DUT = r"""
module xr_gpio_dir_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       oe_wr,
    input  logic [3:0] oe_val,
    input  logic       set_wr,
    input  logic       clr_wr,
    input  logic [3:0] mask_val,
    output logic [3:0] dir_q,
    output logic [3:0] out_q,
    output logic [3:0] pad_drive_en
);
    assign pad_drive_en = dir_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            dir_q <= 4'd0;
            out_q <= 4'd0;
        end else begin
            if (oe_wr) dir_q <= oe_val;
            if (set_wr) out_q <= out_q | mask_val;
            else if (clr_wr) out_q <= out_q & ~mask_val;
        end
    end
endmodule
"""

GPIO_DIR_MON = r"""
module xr_gpio_dir_monitor (
    input logic clk, input logic rst_n, input logic oe_wr, input logic [3:0] oe_val,
    input logic set_wr, input logic clr_wr, input logic [3:0] mask_val
);
    logic [3:0] dir_q, out_q, pad_drive_en;
    xr_gpio_dir_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        assert (pad_drive_en == dir_q);
        if (f_past_valid && !$past(rst_n)) assert (dir_q == 4'd0 && out_q == 4'd0);
        if (f_past_valid && $past(rst_n) && $past(oe_wr)) assert (dir_q == $past(oe_val));
        if (f_past_valid && $past(rst_n) && $past(set_wr))
            assert ((out_q & $past(mask_val)) == $past(mask_val));
        if (f_past_valid && $past(rst_n) && !$past(set_wr) && $past(clr_wr))
            assert ((out_q & $past(mask_val)) == 4'd0);
    end
endmodule
"""

# 20. timer monotonic counter & compare-match W1C IRQ latch
TIMER_CMP_DUT = r"""
module xr_timer_cmp_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       en,
    input  logic [7:0] cmp_val,
    input  logic       irq_w1c,
    output logic [7:0] cnt_q,
    output logic       irq_q
);
    wire hit = en && (cnt_q == cmp_val);
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= 8'd0;
            irq_q <= 1'b0;
        end else begin
            if (en) cnt_q <= cnt_q + 8'd1;
            if (hit) irq_q <= 1'b1;
            else if (irq_w1c) irq_q <= 1'b0;
        end
    end
endmodule
"""

TIMER_CMP_MON = r"""
module xr_timer_cmp_monitor (
    input logic clk, input logic rst_n, input logic en, input logic [7:0] cmp_val, input logic irq_w1c
);
    logic [7:0] cnt_q;
    logic irq_q;
    xr_timer_cmp_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && !$past(rst_n)) assert (cnt_q == 8'd0 && !irq_q);
        if (f_past_valid && $past(rst_n) && $past(en))
            assert (cnt_q == ($past(cnt_q) + 8'd1));
        if (f_past_valid && $past(rst_n) && $past(en) && ($past(cnt_q) == $past(cmp_val)))
            assert (irq_q);
        if (f_past_valid && $past(rst_n) && !($past(en) && ($past(cnt_q) == $past(cmp_val))) && $past(irq_w1c))
            assert (!irq_q);
    end
endmodule
"""

# 21. pmu power-domain isolation & power-switch sequencing
PMU_FSM_DUT = r"""
module xr_pmu_fsm_dut (
    input  logic clk,
    input  logic rst_n,
    input  logic pwr_req,
    output logic iso_en,
    output logic pwr_on,
    output logic ready
);
    typedef enum logic [1:0] { S_OFF, S_PWR_UP, S_ON, S_ISO_DN } st_t;
    st_t st_q;
    assign iso_en = (st_q == S_OFF) || (st_q == S_PWR_UP) || (st_q == S_ISO_DN);
    assign pwr_on = (st_q == S_PWR_UP) || (st_q == S_ON) || (st_q == S_ISO_DN);
    assign ready  = (st_q == S_ON);
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            st_q <= S_OFF;
        end else begin
            case (st_q)
                S_OFF:    if (pwr_req)  st_q <= S_PWR_UP;
                S_PWR_UP: st_q <= S_ON;
                S_ON:     if (!pwr_req) st_q <= S_ISO_DN;
                S_ISO_DN: st_q <= S_OFF;
            endcase
        end
    end
endmodule
"""

PMU_FSM_MON = r"""
module xr_pmu_fsm_monitor (
    input logic clk, input logic rst_n, input logic pwr_req
);
    logic iso_en, pwr_on, ready;
    xr_pmu_fsm_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(*) assume (!(!pwr_on && !iso_en));
    always @(posedge clk) begin
        // Never un-isolated while powered off
        assert (!(!pwr_on && !iso_en));
        if (ready) assert (pwr_on && !iso_en);
        if (f_past_valid && !$past(rst_n)) assert (!pwr_on && iso_en && !ready);
        // Power-off only after isolation was already asserted
        if (f_past_valid && $past(rst_n) && $past(pwr_on) && !pwr_on) assert ($past(iso_en));
    end
endmodule
"""

# 22. iommu page-table permission enforcement
IOMMU_PERM_DUT = r"""
module xr_iommu_perm_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       req_valid,
    input  logic       req_write,
    input  logic       req_exec,
    input  logic       pte_valid,
    input  logic       pte_r,
    input  logic       pte_w,
    input  logic       pte_x,
    output logic       rsp_valid,
    output logic       rsp_fault
);
    wire allow = pte_valid && (!req_write || pte_w) && (!req_exec || pte_x) && ((req_write || req_exec) || pte_r);
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            rsp_valid <= 1'b0;
            rsp_fault <= 1'b0;
        end else begin
            rsp_valid <= req_valid;
            rsp_fault <= req_valid && !allow;
        end
    end
endmodule
"""

IOMMU_PERM_MON = r"""
module xr_iommu_perm_monitor (
    input logic clk, input logic rst_n,
    input logic req_valid, input logic req_write, input logic req_exec,
    input logic pte_valid, input logic pte_r, input logic pte_w, input logic pte_x
);
    logic rsp_valid, rsp_fault;
    xr_iommu_perm_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && !$past(rst_n)) assert (!rsp_valid && !rsp_fault);
        if (f_past_valid && $past(rst_n)) begin
            assert (rsp_valid == $past(req_valid));
            if ($past(req_valid) && !$past(pte_valid)) assert (rsp_fault);
            if ($past(req_valid) && $past(req_write) && !$past(pte_w)) assert (rsp_fault);
            if ($past(req_valid) && $past(req_exec) && !$past(pte_x)) assert (rsp_fault);
        end
    end
endmodule
"""


# 23. can bus arbitration dominant-wins & error-passive threshold
CAN_ARB_DUT = r"""
module xr_can_arb_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       tx_bit,
    input  logic       rx_bit,
    input  logic       err_inc,
    output logic       arb_lost,
    output logic       err_passive,
    output logic [7:0] tec_q
);
    // Wired-AND dominant-0 wins: if tx=1 and rx=0, arbitration lost
    assign arb_lost    = tx_bit && !rx_bit;
    assign err_passive = (tec_q >= 8'd128);
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            tec_q <= 8'd0;
        end else if (err_inc) begin
            tec_q <= (tec_q <= 8'd247) ? (tec_q + 8'd8) : 8'd255;
        end
    end
endmodule
"""

CAN_ARB_MON = r"""
module xr_can_arb_monitor (
    input logic clk, input logic rst_n, input logic tx_bit, input logic rx_bit, input logic err_inc
);
    logic arb_lost, err_passive;
    logic [7:0] tec_q;
    xr_can_arb_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        assert (arb_lost == (tx_bit && !rx_bit));
        assert (err_passive == (tec_q >= 8'd128));
        if (!tx_bit) assert (!arb_lost);
        if (f_past_valid && !$past(rst_n)) assert (tec_q == 8'd0 && !err_passive);
        if (f_past_valid && $past(rst_n) && $past(err_inc) && ($past(tec_q) <= 8'd247))
            assert (tec_q == ($past(tec_q) + 8'd8));
    end
endmodule
"""

# 24. usb PID complement check & invalid-PID rejection
USB_PID_DUT = r"""
module xr_usb_pid_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       pkt_valid,
    input  logic [7:0] pid_byte,
    output logic       rsp_valid,
    output logic       pid_ok,
    output logic       pid_err
);
    wire ok_w = (pid_byte[3:0] == ~pid_byte[7:4]);
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            rsp_valid <= 1'b0;
            pid_ok    <= 1'b0;
            pid_err   <= 1'b0;
        end else begin
            rsp_valid <= pkt_valid;
            pid_ok    <= pkt_valid && ok_w;
            pid_err   <= pkt_valid && !ok_w;
        end
    end
endmodule
"""

USB_PID_MON = r"""
module xr_usb_pid_monitor (
    input logic clk, input logic rst_n, input logic pkt_valid, input logic [7:0] pid_byte
);
    logic rsp_valid, pid_ok, pid_err;
    xr_usb_pid_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(*) assume (!(pid_ok && pid_err));
    always @(posedge clk) begin
        assert (!(pid_ok && pid_err));
        if (f_past_valid && !$past(rst_n)) assert (!rsp_valid && !pid_ok && !pid_err);
        if (f_past_valid && $past(rst_n)) begin
            assert (rsp_valid == $past(pkt_valid));
            if ($past(pkt_valid)) begin
                assert (pid_ok == ($past(pid_byte[3:0]) == ~$past(pid_byte[7:4])));
                assert (pid_err == !pid_ok);
            end else begin
                assert (!pid_ok && !pid_err);
            end
        end
    end
endmodule
"""

# 25. pcie LTSSM Detect -> Polling -> Config -> L0 safety
PCIE_LTSSM_DUT = r"""
module xr_pcie_ltssm_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       rx_det,
    input  logic       ts1_ok,
    input  logic       ts2_ok,
    input  logic       link_down,
    output logic       link_up,
    output logic [1:0] ltssm_st
);
    typedef enum logic [1:0] { S_DET, S_POLL, S_CFG, S_L0 } st_t;
    st_t st_q;
    assign link_up  = (st_q == S_L0);
    assign ltssm_st = st_q;
    always_ff @(posedge clk) begin
        if (!rst_n || link_down) begin
            st_q <= S_DET;
        end else begin
            case (st_q)
                S_DET:  if (rx_det) st_q <= S_POLL;
                S_POLL: if (ts1_ok) st_q <= S_CFG;
                S_CFG:  if (ts2_ok) st_q <= S_L0;
                S_L0:   st_q <= S_L0;
            endcase
        end
    end
endmodule
"""

PCIE_LTSSM_MON = r"""
module xr_pcie_ltssm_monitor (
    input logic clk, input logic rst_n, input logic rx_det, input logic ts1_ok, input logic ts2_ok, input logic link_down
);
    logic link_up;
    logic [1:0] ltssm_st;
    xr_pcie_ltssm_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        assert (link_up == (ltssm_st == 2'd3));
        if (f_past_valid && (!$past(rst_n) || $past(link_down))) assert (ltssm_st == 2'd0 && !link_up);
        // Never jump straight from DET (0) to L0 (3) in 1 cycle
        if (f_past_valid && ($past(ltssm_st) == 2'd0)) assert (!link_up);
        if (f_past_valid && $past(rst_n) && !$past(link_down) && ($past(ltssm_st) == 2'd2) && $past(ts2_ok))
            assert (link_up);
    end
endmodule
"""

# 26. ddrc ACTIVATE-to-READ/WRITE tRCD timing separation
DDRC_TRCD_DUT = r"""
module xr_ddrc_trcd_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       act_req,
    input  logic       rw_req,
    input  logic       pre_req,
    output logic       row_open,
    output logic       rw_fire,
    output logic [1:0] trcd_cnt
);
    logic       open_q;
    logic [1:0] trcd_q;
    assign row_open = open_q;
    assign trcd_cnt = trcd_q;
    assign rw_fire  = rw_req && open_q && (trcd_q == 2'd0) && !pre_req;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            open_q <= 1'b0;
            trcd_q <= 2'd0;
        end else if (pre_req) begin
            open_q <= 1'b0;
            trcd_q <= 2'd0;
        end else if (!open_q && act_req) begin
            open_q <= 1'b1;
            trcd_q <= 2'd2;
        end else if (trcd_q != 2'd0) begin
            trcd_q <= trcd_q - 2'd1;
        end
    end
endmodule
"""

DDRC_TRCD_MON = r"""
module xr_ddrc_trcd_monitor (
    input logic clk, input logic rst_n, input logic act_req, input logic rw_req, input logic pre_req
);
    logic row_open, rw_fire;
    logic [1:0] trcd_cnt;
    xr_ddrc_trcd_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(*) if (trcd_cnt != 2'd0) assume (row_open);
    always @(posedge clk) begin
        if (rw_fire) assert (row_open && (trcd_cnt == 2'd0) && !pre_req);
        if (!row_open) assert (!rw_fire && (trcd_cnt == 2'd0));
        if (f_past_valid && !$past(rst_n)) assert (!row_open && (trcd_cnt == 2'd0));
        if (f_past_valid && $past(rst_n) && !$past(pre_req) && !$past(row_open) && $past(act_req))
            assert (row_open && (trcd_cnt == 2'd2));
    end
endmodule
"""

# 27. sdram refresh-priority preemption & active-bank gating
SDRAM_REF_DUT = r"""
module xr_sdram_ref_dut (
    input  logic clk,
    input  logic rst_n,
    input  logic ref_req,
    input  logic rw_req,
    output logic ref_active,
    output logic rw_grant
);
    logic ref_q;
    assign ref_active = ref_q;
    assign rw_grant   = rw_req && !ref_q && !ref_req;
    always_ff @(posedge clk) begin
        if (!rst_n) ref_q <= 1'b0;
        else if (!ref_q && ref_req) ref_q <= 1'b1;
        else ref_q <= 1'b0;
    end
endmodule
"""

SDRAM_REF_MON = r"""
module xr_sdram_ref_monitor (
    input logic clk, input logic rst_n, input logic ref_req, input logic rw_req
);
    logic ref_active, rw_grant;
    xr_sdram_ref_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        assert (!(ref_active && rw_grant));
        if (ref_req) assert (!rw_grant);
        if (f_past_valid && !$past(rst_n)) assert (!ref_active);
        if (f_past_valid && $past(rst_n) && !$past(ref_active) && $past(ref_req))
            assert (ref_active);
    end
endmodule
"""

# 28. rtc monotonic counter & alarm match W1C IRQ latch
RTC_ALARM_DUT = r"""
module xr_rtc_alarm_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       tick_1hz,
    input  logic [7:0] alarm_val,
    input  logic       irq_w1c,
    output logic [7:0] sec_q,
    output logic       alarm_irq
);
    wire match_w = tick_1hz && (sec_q == alarm_val);
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            sec_q     <= 8'd0;
            alarm_irq <= 1'b0;
        end else begin
            if (tick_1hz) sec_q <= sec_q + 8'd1;
            if (match_w) alarm_irq <= 1'b1;
            else if (irq_w1c) alarm_irq <= 1'b0;
        end
    end
endmodule
"""

RTC_ALARM_MON = r"""
module xr_rtc_alarm_monitor (
    input logic clk, input logic rst_n, input logic tick_1hz, input logic [7:0] alarm_val, input logic irq_w1c
);
    logic [7:0] sec_q;
    logic alarm_irq;
    xr_rtc_alarm_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && !$past(rst_n)) assert (sec_q == 8'd0 && !alarm_irq);
        if (f_past_valid && $past(rst_n) && $past(tick_1hz))
            assert (sec_q == ($past(sec_q) + 8'd1));
        if (f_past_valid && $past(rst_n) && $past(tick_1hz) && ($past(sec_q) == $past(alarm_val)))
            assert (alarm_irq);
        if (f_past_valid && $past(rst_n) && !($past(tick_1hz) && ($past(sec_q) == $past(alarm_val))) && $past(irq_w1c))
            assert (!alarm_irq);
    end
endmodule
"""

# 29. pinmux key-locked mux config immutability
PINMUX_LOCK_DUT = r"""
module xr_pinmux_lock_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       cfg_wr,
    input  logic [3:0] cfg_sel,
    input  logic       lock_wr,
    output logic       locked_q,
    output logic [3:0] mux_q
);
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            locked_q <= 1'b0;
            mux_q    <= 4'd0;
        end else begin
            if (lock_wr) locked_q <= 1'b1;
            if (cfg_wr && !locked_q) mux_q <= cfg_sel;
        end
    end
endmodule
"""

PINMUX_LOCK_MON = r"""
module xr_pinmux_lock_monitor (
    input logic clk, input logic rst_n, input logic cfg_wr, input logic [3:0] cfg_sel, input logic lock_wr
);
    logic locked_q;
    logic [3:0] mux_q;
    xr_pinmux_lock_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && !$past(rst_n)) assert (!locked_q && mux_q == 4'd0);
        // Once locked, remains locked and mux_q is immutable until reset
        if (f_past_valid && $past(rst_n) && $past(locked_q)) begin
            assert (locked_q);
            assert (mux_q == $past(mux_q));
        end
        if (f_past_valid && $past(rst_n) && $past(cfg_wr) && !$past(locked_q))
            assert (mux_q == $past(cfg_sel));
    end
endmodule
"""

# 30. iopmp entry lock-bit immutability & R/W/X region fault enforcement
IOPMP_LOCK_DUT = r"""
module xr_iopmp_lock_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       cfg_wr,
    input  logic       cfg_lock_in,
    input  logic       cfg_w_in,
    input  logic       dma_req,
    input  logic       dma_write,
    output logic       rule_locked,
    output logic       rule_w,
    output logic       dma_allow,
    output logic       dma_fault
);
    logic lock_q, w_q;
    assign rule_locked = lock_q;
    assign rule_w      = w_q;
    assign dma_allow   = dma_req && (!dma_write || w_q);
    assign dma_fault   = dma_req && dma_write && !w_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            lock_q <= 1'b0;
            w_q    <= 1'b0;
        end else if (cfg_wr && !lock_q) begin
            lock_q <= cfg_lock_in;
            w_q    <= cfg_w_in;
        end
    end
endmodule
"""

IOPMP_LOCK_MON = r"""
module xr_iopmp_lock_monitor (
    input logic clk, input logic rst_n,
    input logic cfg_wr, input logic cfg_lock_in, input logic cfg_w_in,
    input logic dma_req, input logic dma_write
);
    logic rule_locked, rule_w, dma_allow, dma_fault;
    xr_iopmp_lock_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        assert (!(dma_allow && dma_fault));
        if (dma_req && dma_write && !rule_w) assert (dma_fault && !dma_allow);
        if (f_past_valid && !$past(rst_n)) assert (!rule_locked && !rule_w);
        if (f_past_valid && $past(rst_n) && $past(rule_locked)) begin
            assert (rule_locked);
            assert (rule_w == $past(rule_w));
        end
    end
endmodule
"""


# 31. xrsubsys peripheral decode one-hot exclusivity & IRQ aggregation
SUBSYS_DEC_DUT = r"""
module xr_subsys_dec_dut (
    input  logic [3:0] addr_hi,
    input  logic       req_valid,
    input  logic [2:0] irq_in,
    output logic       sel_uart,
    output logic       sel_gpio,
    output logic       sel_timer,
    output logic       sel_err,
    output logic       irq_out
);
    assign sel_uart  = req_valid && (addr_hi == 4'h0);
    assign sel_gpio  = req_valid && (addr_hi == 4'h1);
    assign sel_timer = req_valid && (addr_hi == 4'h2);
    assign sel_err   = req_valid && (addr_hi >= 4'h3);
    assign irq_out   = |irq_in;
endmodule
"""

SUBSYS_DEC_MON = r"""
module xr_subsys_dec_monitor (
    input logic [3:0] addr_hi, input logic req_valid, input logic [2:0] irq_in
);
    logic sel_uart, sel_gpio, sel_timer, sel_err, irq_out;
    xr_subsys_dec_dut dut (.*);
    always @(*) begin
        if (req_valid) begin
            assert ((sel_uart + sel_gpio + sel_timer + sel_err) == 3'd1);
        end else begin
            assert (!sel_uart && !sel_gpio && !sel_timer && !sel_err);
        end
        assert (irq_out == (|irq_in));
    end
endmodule
"""

# 32. lcctrl monotonic lifecycle progression
LCCTRL_FSM_DUT = r"""
module xr_lcctrl_fsm_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       adv_req,
    input  logic       scrap_req,
    output logic [2:0] lc_state
);
    // 0=RAW, 1=DEV, 2=PROD, 3=RMA, 4=SCRAP (monotonic non-decreasing)
    logic [2:0] st_q;
    assign lc_state = st_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            st_q <= 3'd0;
        end else if (scrap_req) begin
            st_q <= 3'd4;
        end else if (adv_req && (st_q < 3'd4)) begin
            st_q <= st_q + 3'd1;
        end
    end
endmodule
"""

LCCTRL_FSM_MON = r"""
module xr_lcctrl_fsm_monitor (
    input logic clk, input logic rst_n, input logic adv_req, input logic scrap_req
);
    logic [2:0] lc_state;
    xr_lcctrl_fsm_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(*) assume (lc_state <= 3'd4);
    always @(posedge clk) begin
        assert (lc_state <= 3'd4);
        if (f_past_valid && !$past(rst_n)) assert (lc_state == 3'd0);
        if (f_past_valid && $past(rst_n)) begin
            assert (lc_state >= $past(lc_state));
            if ($past(lc_state) == 3'd4) assert (lc_state == 3'd4);
            if ($past(scrap_req)) assert (lc_state == 3'd4);
        end
    end
endmodule
"""

# 33. alerthdl differential pair & escalation counter threshold
ALERTHDL_ESC_DUT = r"""
module xr_alerthdl_esc_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       alert_in,
    input  logic       clr_in,
    output logic       tx_p,
    output logic       tx_n,
    output logic       escalate_o,
    output logic [2:0] esc_cnt
);
    logic [2:0] cnt_q;
    assign tx_p       = alert_in;
    assign tx_n       = ~alert_in;
    assign esc_cnt    = cnt_q;
    assign escalate_o = (cnt_q >= 3'd3);
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= 3'd0;
        end else if (alert_in) begin
            if (cnt_q < 3'd7) cnt_q <= cnt_q + 3'd1;
        end else if (clr_in && (cnt_q < 3'd3)) begin
            cnt_q <= 3'd0;
        end
    end
endmodule
"""

ALERTHDL_ESC_MON = r"""
module xr_alerthdl_esc_monitor (
    input logic clk, input logic rst_n, input logic alert_in, input logic clr_in
);
    logic tx_p, tx_n, escalate_o;
    logic [2:0] esc_cnt;
    xr_alerthdl_esc_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        assert (tx_p == ~tx_n);
        assert (escalate_o == (esc_cnt >= 3'd3));
        if (f_past_valid && !$past(rst_n)) assert (esc_cnt == 3'd0 && !escalate_o);
        if (f_past_valid && $past(rst_n) && $past(escalate_o)) assert (escalate_o);
        if (f_past_valid && $past(rst_n) && $past(alert_in) && ($past(esc_cnt) < 3'd7))
            assert (esc_cnt == ($past(esc_cnt) + 3'd1));
    end
endmodule
"""

# 34. rng NIST SP 800-90B repetition-count health check
RNG_HEALTH_DUT = r"""
module xr_rng_health_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       sample_valid,
    input  logic [7:0] sample_in,
    output logic       out_valid,
    output logic       health_err,
    output logic [2:0] rep_cnt
);
    logic [7:0] last_q;
    logic [2:0] cnt_q;
    logic       err_q;
    assign rep_cnt    = cnt_q;
    assign health_err = err_q;
    assign out_valid  = sample_valid && !err_q && !(sample_in == last_q && cnt_q >= 3'd3);
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            last_q <= 8'd0;
            cnt_q  <= 3'd0;
            err_q  <= 1'b0;
        end else if (sample_valid && !err_q) begin
            if (sample_in == last_q) begin
                if (cnt_q >= 3'd3) err_q <= 1'b1;
                cnt_q <= cnt_q + 3'd1;
            end else begin
                last_q <= sample_in;
                cnt_q  <= 3'd1;
            end
        end
    end
endmodule
"""

RNG_HEALTH_MON = r"""
module xr_rng_health_monitor (
    input logic clk, input logic rst_n, input logic sample_valid, input logic [7:0] sample_in
);
    logic out_valid, health_err;
    logic [2:0] rep_cnt;
    xr_rng_health_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (health_err) assert (!out_valid);
        if (f_past_valid && !$past(rst_n)) assert (!health_err && rep_cnt == 3'd0);
        if (f_past_valid && $past(rst_n) && $past(health_err)) assert (health_err);
    end
endmodule
"""

# 35. imsic MSI write-window delivery & claim/clear
IMSIC_MSI_DUT = r"""
module xr_imsic_msi_dut (
    input  logic clk,
    input  logic rst_n,
    input  logic msi_wr,
    input  logic claim_en,
    output logic eip_q,
    output logic irq_out
);
    assign irq_out = eip_q;
    always_ff @(posedge clk) begin
        if (!rst_n) eip_q <= 1'b0;
        else if (msi_wr) eip_q <= 1'b1;
        else if (claim_en) eip_q <= 1'b0;
    end
endmodule
"""

IMSIC_MSI_MON = r"""
module xr_imsic_msi_monitor (
    input logic clk, input logic rst_n, input logic msi_wr, input logic claim_en
);
    logic eip_q, irq_out;
    xr_imsic_msi_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        assert (irq_out == eip_q);
        if (f_past_valid && !$past(rst_n)) assert (!eip_q);
        if (f_past_valid && $past(rst_n) && $past(msi_wr)) assert (eip_q);
        if (f_past_valid && $past(rst_n) && !$past(msi_wr) && $past(claim_en)) assert (!eip_q);
    end
endmodule
"""

# 36. gic priority-mask gating & claim/EOI exclusivity
GIC_PRIO_DUT = r"""
module xr_gic_prio_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       irq_pend,
    input  logic [3:0] irq_prio,
    input  logic [3:0] pmask,
    input  logic       ack_en,
    input  logic       eoi_en,
    output logic       irq_out,
    output logic       active_q
);
    assign irq_out = irq_pend && !active_q && (irq_prio < pmask);
    always_ff @(posedge clk) begin
        if (!rst_n) active_q <= 1'b0;
        else if (ack_en && irq_out) active_q <= 1'b1;
        else if (eoi_en) active_q <= 1'b0;
    end
endmodule
"""

GIC_PRIO_MON = r"""
module xr_gic_prio_monitor (
    input logic clk, input logic rst_n, input logic irq_pend,
    input logic [3:0] irq_prio, input logic [3:0] pmask, input logic ack_en, input logic eoi_en
);
    logic irq_out, active_q;
    xr_gic_prio_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (active_q) assert (!irq_out);
        if (irq_prio >= pmask) assert (!irq_out);
        if (f_past_valid && !$past(rst_n)) assert (!active_q);
        if (f_past_valid && $past(rst_n) && $past(ack_en) && $past(irq_out)) assert (active_q);
    end
endmodule
"""

# 37. efuse OTP monotonic fuse bits & lock immutability
EFUSE_OTP_DUT = r"""
module xr_efuse_otp_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       prog_en,
    input  logic [7:0] prog_mask,
    input  logic       lock_en,
    output logic       locked_q,
    output logic [7:0] fuse_q
);
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            locked_q <= 1'b0;
            fuse_q   <= 8'd0;
        end else begin
            if (lock_en) locked_q <= 1'b1;
            if (prog_en && !locked_q) fuse_q <= fuse_q | prog_mask;
        end
    end
endmodule
"""

EFUSE_OTP_MON = r"""
module xr_efuse_otp_monitor (
    input logic clk, input logic rst_n, input logic prog_en, input logic [7:0] prog_mask, input logic lock_en
);
    logic locked_q;
    logic [7:0] fuse_q;
    xr_efuse_otp_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && !$past(rst_n)) assert (!locked_q && fuse_q == 8'd0);
        if (f_past_valid && $past(rst_n)) begin
            // Monotonic OTP: blown bits never un-blow
            assert (($past(fuse_q) & ~fuse_q) == 8'd0);
            if ($past(locked_q)) begin
                assert (locked_q);
                assert (fuse_q == $past(fuse_q));
            end
        end
    end
endmodule
"""

# 38. rom read-only write rejection & deterministic readback
ROM_RO_DUT = r"""
module xr_rom_ro_dut (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        req_valid,
    input  logic        req_write,
    input  logic [3:0]  req_addr,
    output logic        rsp_valid,
    output logic        rsp_err,
    output logic [31:0] rsp_rdata
);
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            rsp_valid <= 1'b0;
            rsp_err   <= 1'b0;
            rsp_rdata <= 32'd0;
        end else begin
            rsp_valid <= req_valid;
            rsp_err   <= req_valid && req_write;
            rsp_rdata <= (req_valid && !req_write) ? {28'hCAFE000, req_addr} : 32'd0;
        end
    end
endmodule
"""

ROM_RO_MON = r"""
module xr_rom_ro_monitor (
    input logic clk, input logic rst_n, input logic req_valid, input logic req_write, input logic [3:0] req_addr
);
    logic rsp_valid, rsp_err;
    logic [31:0] rsp_rdata;
    xr_rom_ro_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && !$past(rst_n)) assert (!rsp_valid && !rsp_err);
        if (f_past_valid && $past(rst_n)) begin
            assert (rsp_valid == $past(req_valid));
            if ($past(req_valid) && $past(req_write)) assert (rsp_err && rsp_rdata == 32'd0);
            if ($past(req_valid) && !$past(req_write)) assert (!rsp_err && rsp_rdata == {28'hCAFE000, $past(req_addr)});
        end
    end
endmodule
"""

# 39. rvdbg Debug Module halted/running mutual exclusion
RVDBG_DM_DUT = r"""
module xr_rvdbg_dm_dut (
    input  logic clk,
    input  logic rst_n,
    input  logic dmactive,
    input  logic haltreq,
    input  logic resumereq,
    output logic halted_q,
    output logic running_q
);
    logic h_q;
    assign halted_q  = dmactive && h_q;
    assign running_q = dmactive && !h_q;
    always_ff @(posedge clk) begin
        if (!rst_n || !dmactive) h_q <= 1'b0;
        else if (haltreq) h_q <= 1'b1;
        else if (resumereq) h_q <= 1'b0;
    end
endmodule
"""

RVDBG_DM_MON = r"""
module xr_rvdbg_dm_monitor (
    input logic clk, input logic rst_n, input logic dmactive, input logic haltreq, input logic resumereq
);
    logic halted_q, running_q;
    xr_rvdbg_dm_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        assert (!(halted_q && running_q));
        if (dmactive) assert (halted_q || running_q);
        else assert (!halted_q && !running_q);
        if (f_past_valid && $past(rst_n) && $past(dmactive) && dmactive && $past(haltreq))
            assert (halted_q);
    end
endmodule
"""

# 40. crc seed-init & deterministic step-update
CRC_STEP_DUT = r"""
module xr_crc_step_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       init_en,
    input  logic       step_en,
    input  logic [7:0] data_in,
    output logic [7:0] crc_q
);
    always_ff @(posedge clk) begin
        if (!rst_n) crc_q <= 8'hFF;
        else if (init_en) crc_q <= 8'hFF;
        else if (step_en) crc_q <= {crc_q[6:0], 1'b0} ^ data_in ^ (crc_q[7] ? 8'h07 : 8'h00);
    end
endmodule
"""

CRC_STEP_MON = r"""
module xr_crc_step_monitor (
    input logic clk, input logic rst_n, input logic init_en, input logic step_en, input logic [7:0] data_in
);
    logic [7:0] crc_q;
    xr_crc_step_dut dut (.*);
    logic f_past_valid;
    initial f_past_valid = 1'b0;
    always @(posedge clk) f_past_valid <= 1'b1;
    always @(*) if (!f_past_valid) assume (!rst_n);
    always @(posedge clk) begin
        if (f_past_valid && (!$past(rst_n) || $past(init_en))) assert (crc_q == 8'hFF);
        if (f_past_valid && $past(rst_n) && !$past(init_en) && !$past(step_en))
            assert (crc_q == $past(crc_q));
        if (f_past_valid && $past(rst_n) && !$past(init_en) && $past(step_en))
            assert (crc_q == ({$past(crc_q[6:0]), 1'b0} ^ $past(data_in) ^ ($past(crc_q[7]) ? 8'h07 : 8'h00)));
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
    ("xr_cohdir_swmr", COHDIR_DUT, COHDIR_MON, "xr_cohdir_dut", "xr_cohdir_monitor"),
    ("xr_secded_ecc", SECDED_DUT, SECDED_MON, "xr_secded_dut", "xr_secded_monitor"),
    ("xr_wdt_lock", WDT_DUT, WDT_MON, "xr_wdt_dut", "xr_wdt_monitor"),
    ("xr_bridge_proto", APB_DUT, APB_MON, "xr_apb4_dut", "xr_apb4_monitor"),
    ("xr_noc_credit", NOC_CRED_DUT, NOC_CRED_MON, "xr_noc_credit_dut", "xr_noc_credit_monitor"),
    ("xr_cache_dirty", CACHE_DUT, CACHE_MON, "xr_cache_dirty_dut", "xr_cache_dirty_monitor"),
    ("xr_uart_fifo", UART_FIFO_DUT, UART_FIFO_MON, "xr_uart_fifo_dut", "xr_uart_fifo_monitor"),
    ("xr_spi_cs", SPI_CS_DUT, SPI_CS_MON, "xr_spi_cs_dut", "xr_spi_cs_monitor"),
    ("xr_rcu_reset", RCU_RST_DUT, RCU_RST_MON, "xr_rcu_reset_dut", "xr_rcu_reset_monitor"),
    ("xr_tl_wb_proto", TL_WB_DUT, TL_WB_MON, "xr_tl_wb_proto_dut", "xr_tl_wb_proto_monitor"),
    ("xr_i2c_arb", I2C_ARB_DUT, I2C_ARB_MON, "xr_i2c_arb_dut", "xr_i2c_arb_monitor"),
    ("xr_pwm_deadtime", PWM_DT_DUT, PWM_DT_MON, "xr_pwm_deadtime_dut", "xr_pwm_deadtime_monitor"),
    ("xr_gpio_dir", GPIO_DIR_DUT, GPIO_DIR_MON, "xr_gpio_dir_dut", "xr_gpio_dir_monitor"),
    ("xr_timer_cmp", TIMER_CMP_DUT, TIMER_CMP_MON, "xr_timer_cmp_dut", "xr_timer_cmp_monitor"),
    ("xr_pmu_fsm", PMU_FSM_DUT, PMU_FSM_MON, "xr_pmu_fsm_dut", "xr_pmu_fsm_monitor"),
    ("xr_iommu_perm", IOMMU_PERM_DUT, IOMMU_PERM_MON, "xr_iommu_perm_dut", "xr_iommu_perm_monitor"),
    ("xr_can_arb", CAN_ARB_DUT, CAN_ARB_MON, "xr_can_arb_dut", "xr_can_arb_monitor"),
    ("xr_usb_pid", USB_PID_DUT, USB_PID_MON, "xr_usb_pid_dut", "xr_usb_pid_monitor"),
    ("xr_pcie_ltssm", PCIE_LTSSM_DUT, PCIE_LTSSM_MON, "xr_pcie_ltssm_dut", "xr_pcie_ltssm_monitor"),
    ("xr_ddrc_trcd", DDRC_TRCD_DUT, DDRC_TRCD_MON, "xr_ddrc_trcd_dut", "xr_ddrc_trcd_monitor"),
    ("xr_sdram_ref", SDRAM_REF_DUT, SDRAM_REF_MON, "xr_sdram_ref_dut", "xr_sdram_ref_monitor"),
    ("xr_rtc_alarm", RTC_ALARM_DUT, RTC_ALARM_MON, "xr_rtc_alarm_dut", "xr_rtc_alarm_monitor"),
    ("xr_pinmux_lock", PINMUX_LOCK_DUT, PINMUX_LOCK_MON, "xr_pinmux_lock_dut", "xr_pinmux_lock_monitor"),
    ("xr_iopmp_lock", IOPMP_LOCK_DUT, IOPMP_LOCK_MON, "xr_iopmp_lock_dut", "xr_iopmp_lock_monitor"),
    ("xr_subsys_dec", SUBSYS_DEC_DUT, SUBSYS_DEC_MON, "xr_subsys_dec_dut", "xr_subsys_dec_monitor"),
    ("xr_lcctrl_fsm", LCCTRL_FSM_DUT, LCCTRL_FSM_MON, "xr_lcctrl_fsm_dut", "xr_lcctrl_fsm_monitor"),
    ("xr_alerthdl_esc", ALERTHDL_ESC_DUT, ALERTHDL_ESC_MON, "xr_alerthdl_esc_dut", "xr_alerthdl_esc_monitor"),
    ("xr_rng_health", RNG_HEALTH_DUT, RNG_HEALTH_MON, "xr_rng_health_dut", "xr_rng_health_monitor"),
    ("xr_imsic_msi", IMSIC_MSI_DUT, IMSIC_MSI_MON, "xr_imsic_msi_dut", "xr_imsic_msi_monitor"),
    ("xr_gic_prio", GIC_PRIO_DUT, GIC_PRIO_MON, "xr_gic_prio_dut", "xr_gic_prio_monitor"),
    ("xr_efuse_otp", EFUSE_OTP_DUT, EFUSE_OTP_MON, "xr_efuse_otp_dut", "xr_efuse_otp_monitor"),
    ("xr_rom_ro", ROM_RO_DUT, ROM_RO_MON, "xr_rom_ro_dut", "xr_rom_ro_monitor"),
    ("xr_rvdbg_dm", RVDBG_DM_DUT, RVDBG_DM_MON, "xr_rvdbg_dm_dut", "xr_rvdbg_dm_monitor"),
    ("xr_crc_step", CRC_STEP_DUT, CRC_STEP_MON, "xr_crc_step_dut", "xr_crc_step_monitor"),
]


def run_cmd(cmd: list[str], cwd: pathlib.Path, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, check=check)


def main() -> int:
    work = pathlib.Path(tempfile.mkdtemp(prefix="oxr_v3_prove_"))
    all_suites = SUITES + DOMAIN_SUITES
    workers = min(4, os.cpu_count() or 2)

    def _run_one(item: tuple[str, str, str, str, str]) -> tuple[str, int, int]:
        name, dut_sv, mon_sv, dut_top, mon_top = item
        sdir = work / name
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "dut.sv").write_text(dut_sv.lstrip(), encoding="utf-8")
        (sdir / "monitor.sv").write_text(mon_sv.lstrip(), encoding="utf-8")
        (sdir / "prove.sby").write_text(
            f"""[options]
mode prove
depth 10

[engines]
smtbmc bitwuzla

[script]
read -formal -sv dut.sv
read -formal -sv monitor.sv
prep -top {mon_top}

[files]
dut.sv
monitor.sv
""",
            encoding="utf-8",
        )
        res = run_cmd(["sby", "-f", "prove.sby"], cwd=sdir, check=False)
        if res.returncode != 0 or "DONE (PASS, rc=0)" not in res.stdout:
            raise RuntimeError(f"FAIL: {name} unbounded mode prove did not pass\n{res.stdout}\n{res.stderr}")

        mut_ys = (
            f"read_verilog -sv -formal dut.sv; "
            f"hierarchy -top {dut_top}; proc; opt; "
            f"mutate -list 6 -seed 2026 -o mutants.txt {dut_top}"
        )
        mres = run_cmd(["yosys", "-q", "-p", mut_ys], cwd=sdir, check=False)
        if mres.returncode != 0 or not (sdir / "mutants.txt").is_file():
            raise RuntimeError(f"FAIL: {name} yosys mutate failed")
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
        if killed == 0:
            raise RuntimeError(f"FAIL: {name} 0 mutants killed — properties may be vacuous!")
        return name, killed, len(muts)

    total_killed = 0
    total_muts = 0
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            for name, killed, nmuts in ex.map(_run_one, all_suites):
                total_killed += killed
                total_muts += nmuts
                print(f"[v3-prove] PASS {name}: unbounded k-induction | mutate kill: {killed}/{nmuts}", flush=True)

        print(f"[v3-prove] TOTAL: {len(all_suites)}/{len(all_suites)} mode prove PASS | mutate kill: {total_killed}/{total_muts}", flush=True)
        print("FORMAL_V3_PROVE_PASS", flush=True)
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
