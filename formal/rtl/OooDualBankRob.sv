// Public synthesizable 4-entry even/odd dual-bank 2-stage retiring & checkpointed ROB (T13).
module OooDualBankRob (
    input  wire       clk,
    input  wire       rst_n,
    // 2-wide even/odd dual-bank dispatch
    input  wire       alloc0_en,
    input  wire       alloc1_en,
    input  wire [7:0] alloc0_tag,
    input  wire [7:0] alloc1_tag,
    // Out-of-order writeback completion
    input  wire       wb_en,
    input  wire [1:0] wb_idx,
    // Branch-mispredict speculative checkpoint rollback
    input  wire       ckpt_flush,
    input  wire [3:0] ckpt_mask,
    input  wire [1:0] ckpt_tail,
    input  wire [2:0] ckpt_occ,
    // Observability & architectural retirement outputs
    output wire [1:0] alloc0_idx,
    output wire [1:0] alloc1_idx,
    output wire       alloc0_bank,
    output wire       alloc1_bank,
    output wire [1:0] ret_idx,
    output wire       ret_fire,
    output wire [7:0] ret_tag,
    output wire [7:0] commit_cnt,
    output wire [7:0] last_commit
);
    reg [3:0] valid_r;
    reg [3:0] done_r;
    reg [3:0] ret_clear_mask_r;
    reg [7:0] tag_0_r, tag_1_r, tag_2_r, tag_3_r;
    reg [1:0] head_r;
    reg [1:0] tail_r;
    reg [2:0] occ_r;
    reg [7:0] commit_cnt_r;
    reg [7:0] last_commit_r;

`ifndef VERILATOR
    initial begin
        valid_r = 4'd0;
        done_r = 4'd0;
        ret_clear_mask_r = 4'd0;
        tag_0_r = 8'd0;
        tag_1_r = 8'd0;
        tag_2_r = 8'd0;
        tag_3_r = 8'd0;
        head_r = 2'd0;
        tail_r = 2'd0;
        occ_r = 3'd0;
        commit_cnt_r = 8'd0;
        last_commit_r = 8'd0;
    end
`endif

    wire [1:0] a0_idx = tail_r;
    wire [1:0] a1_idx = tail_r + 2'd1;
    wire       can_a0 = alloc0_en && !ckpt_flush && (occ_r <= 3'd3);
    wire       can_a1 = alloc0_en && alloc1_en && !ckpt_flush && (occ_r <= 3'd2);

    wire head_valid = valid_r[head_r];
    wire head_done  = done_r[head_r];
    wire head_clr   = ret_clear_mask_r[head_r];
    wire do_retire  = !ckpt_flush && head_valid && head_done && !head_clr && (occ_r != 3'd0);

    reg [7:0] head_tag;
    always @(*) begin
        case (head_r)
            2'd0:    head_tag = tag_0_r;
            2'd1:    head_tag = tag_1_r;
            2'd2:    head_tag = tag_2_r;
            default: head_tag = tag_3_r;
        endcase
    end

    assign alloc0_idx  = a0_idx;
    assign alloc1_idx  = a1_idx;
    assign alloc0_bank = a0_idx[0];
    assign alloc1_bank = a1_idx[0];
    assign ret_idx     = head_r;
    assign ret_fire    = do_retire;
    assign ret_tag     = head_tag;
    assign commit_cnt  = commit_cnt_r;
    assign last_commit = last_commit_r;

    wire [3:0] a0_oh  = can_a0 ? (4'd1 << a0_idx) : 4'd0;
    wire [3:0] a1_oh  = can_a1 ? (4'd1 << a1_idx) : 4'd0;
    wire [3:0] wb_oh  = (wb_en && !ckpt_flush) ? (4'd1 << wb_idx) : 4'd0;
    wire [3:0] ret_oh = do_retire ? (4'd1 << head_r) : 4'd0;

    wire [2:0] add_cnt = can_a1 ? 3'd2 : (can_a0 ? 3'd1 : 3'd0);
    wire [2:0] sub_cnt = do_retire ? 3'd1 : 3'd0;

    always @(posedge clk) begin
        if (!rst_n) begin
            valid_r          <= 4'd0;
            done_r           <= 4'd0;
            ret_clear_mask_r <= 4'd0;
            tag_0_r          <= 8'd0;
            tag_1_r          <= 8'd0;
            tag_2_r          <= 8'd0;
            tag_3_r          <= 8'd0;
            head_r           <= 2'd0;
            tail_r           <= 2'd0;
            occ_r            <= 3'd0;
            commit_cnt_r     <= 8'd0;
            last_commit_r    <= 8'd0;
        end else if (ckpt_flush) begin
            valid_r          <= valid_r & (~ckpt_mask);
            done_r           <= done_r  & (~ckpt_mask);
            ret_clear_mask_r <= 4'd0;
            tail_r           <= ckpt_tail;
            occ_r            <= ckpt_occ;
        end else begin
            // Stage C1 retiring clear + new 2-wide even/odd dual-bank allocations
            valid_r          <= (valid_r & (~ret_oh)) | a0_oh | a1_oh;
            done_r           <= ((done_r & (~ret_oh) & (~a0_oh) & (~a1_oh)) | (wb_oh & valid_r));
            ret_clear_mask_r <= ret_oh;
            if (can_a0 && a0_idx == 2'd0) tag_0_r <= alloc0_tag;
            else if (can_a1 && a1_idx == 2'd0) tag_0_r <= alloc1_tag;
            if (can_a0 && a0_idx == 2'd1) tag_1_r <= alloc0_tag;
            else if (can_a1 && a1_idx == 2'd1) tag_1_r <= alloc1_tag;
            if (can_a0 && a0_idx == 2'd2) tag_2_r <= alloc0_tag;
            else if (can_a1 && a1_idx == 2'd2) tag_2_r <= alloc1_tag;
            if (can_a0 && a0_idx == 2'd3) tag_3_r <= alloc0_tag;
            else if (can_a1 && a1_idx == 2'd3) tag_3_r <= alloc1_tag;

            if (do_retire) begin
                head_r        <= head_r + 2'd1;
                commit_cnt_r  <= commit_cnt_r + 8'd1;
                last_commit_r <= head_tag;
            end
            tail_r <= tail_r + add_cnt[1:0];
            occ_r  <= occ_r + add_cnt - sub_cnt;
        end
    end
endmodule
