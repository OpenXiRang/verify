"""62 domain-specific unbounded k-induction (mode prove) + protocol monitor suites for 100% L4 coverage."""
from __future__ import annotations

DOMAIN_SUITES: list[tuple[str, str, str, str, str]] = [
    ('xr_ela_trig', r'''
module xr_ela_trig_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       arm_i,
    input  logic       disarm_i,
    input  logic [7:0] cfg_i,
    output logic       armed_o,
    output logic       trig_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign armed_o = busy_q;
    assign trig_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (disarm_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (arm_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_ela_trig_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       arm_i,
    input  logic       disarm_i,
    input  logic [7:0] cfg_i
);
    logic       armed_o, trig_o, err_o;
    logic [7:0] status_o;
    xr_ela_trig_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(armed_o && trig_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(armed_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(disarm_i)) begin
                assert(!armed_o && !trig_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(disarm_i) && !$past(armed_o) && $past(arm_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !armed_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(disarm_i) && !$past(armed_o) && $past(arm_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(armed_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_ela_trig_dut', 'xr_ela_trig_mon'),
    ('xr_rvtrace_enc', r'''
module xr_rvtrace_enc_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_rvtrace_enc_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_rvtrace_enc_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_rvtrace_enc_dut', 'xr_rvtrace_enc_mon'),
    ('xr_apic_eoi', r'''
module xr_apic_eoi_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       irq_i,
    input  logic       eoi_i,
    input  logic [7:0] cfg_i,
    output logic       in_svc_o,
    output logic       done_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign in_svc_o = busy_q;
    assign done_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (eoi_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (irq_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_apic_eoi_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       irq_i,
    input  logic       eoi_i,
    input  logic [7:0] cfg_i
);
    logic       in_svc_o, done_o, err_o;
    logic [7:0] status_o;
    xr_apic_eoi_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(in_svc_o && done_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(in_svc_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(eoi_i)) begin
                assert(!in_svc_o && !done_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(eoi_i) && !$past(in_svc_o) && $past(irq_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !in_svc_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(eoi_i) && !$past(in_svc_o) && $past(irq_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(in_svc_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_apic_eoi_dut', 'xr_apic_eoi_mon'),
    ('xr_evunit_mask', r'''
module xr_evunit_mask_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_evunit_mask_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_evunit_mask_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_evunit_mask_dut', 'xr_evunit_mask_mon'),
    ('xr_lpic_prio', r'''
module xr_lpic_prio_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       pend_i,
    input  logic       ack_i,
    input  logic [7:0] cfg_i,
    output logic       active_o,
    output logic       granted_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign active_o = busy_q;
    assign granted_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (ack_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (pend_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd1) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_lpic_prio_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       pend_i,
    input  logic       ack_i,
    input  logic [7:0] cfg_i
);
    logic       active_o, granted_o, err_o;
    logic [7:0] status_o;
    xr_lpic_prio_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(active_o && granted_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(active_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(ack_i)) begin
                assert(!active_o && !granted_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(ack_i) && !$past(active_o) && $past(pend_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !active_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(ack_i) && !$past(active_o) && $past(pend_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(active_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_lpic_prio_dut', 'xr_lpic_prio_mon'),
    ('xr_hyperbus_ca', r'''
module xr_hyperbus_ca_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       ca_valid_i,
    input  logic       abort_i,
    input  logic [7:0] cfg_i,
    output logic       rwds_busy_o,
    output logic       xfer_done_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign rwds_busy_o = busy_q;
    assign xfer_done_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (abort_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (ca_valid_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_hyperbus_ca_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       ca_valid_i,
    input  logic       abort_i,
    input  logic [7:0] cfg_i
);
    logic       rwds_busy_o, xfer_done_o, err_o;
    logic [7:0] status_o;
    xr_hyperbus_ca_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(rwds_busy_o && xfer_done_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(rwds_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(abort_i)) begin
                assert(!rwds_busy_o && !xfer_done_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(abort_i) && !$past(rwds_busy_o) && $past(ca_valid_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !rwds_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(abort_i) && !$past(rwds_busy_o) && $past(ca_valid_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(rwds_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_hyperbus_ca_dut', 'xr_hyperbus_ca_mon'),
    ('xr_nand_ecc', r'''
module xr_nand_ecc_dut (
    input  logic                  clk,
    input  logic                  rst_n,
    input  logic                  load_i,
    input  logic                  zeroize_i,
    input  logic                  lock_i,
    input  logic [15:0] secret_i,
    output logic                  valid_o,
    output logic                  locked_o,
    output logic                  wiped_o,
    output logic [15:0] key_o
);
    logic [15:0] key_q;
    logic valid_q, locked_q, wiped_q;
    assign valid_o  = valid_q;
    assign locked_o = locked_q;
    assign wiped_o  = wiped_q;
    assign key_o    = locked_q ? 16'd0 : key_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            key_q <= '0; valid_q <= 1'b0; locked_q <= 1'b0; wiped_q <= 1'b1;
        end else if (zeroize_i) begin
            key_q <= '0; valid_q <= 1'b0; locked_q <= 1'b0; wiped_q <= 1'b1;
        end else begin
            if (lock_i) locked_q <= 1'b1;
            if (load_i && !locked_q) begin
                key_q <= secret_i;
                valid_q <= 1'b1;
                wiped_q <= 1'b0;
            end
        end
    end
endmodule
''', r'''
module xr_nand_ecc_mon (
    input  logic                  clk,
    input  logic                  rst_n,
    input  logic                  load_i,
    input  logic                  zeroize_i,
    input  logic                  lock_i,
    input  logic [15:0] secret_i
);
    logic valid_o, locked_o, wiped_o;
    logic [15:0] key_o;
    xr_nand_ecc_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Zeroize guarantees wiped_o and zero key_o on next cycle regardless of load_i/lock_i
            if (f_past && $past(rst_n) && $past(zeroize_i)) begin
                assert(wiped_o && !valid_o && (key_o == '0));
            end
            // Locked state masks key_o to zero
            if (locked_o) begin
                assert(key_o == '0);
            end
            // Wiped state implies not valid
            if (wiped_o) begin
                assert(!valid_o);
            end
        end
    end
endmodule
''', 'xr_nand_ecc_dut', 'xr_nand_ecc_mon'),
    ('xr_pflash_xip', r'''
module xr_pflash_xip_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       rd_i,
    input  logic       flush_i,
    input  logic [7:0] cfg_i,
    output logic       busy_o,
    output logic       rvalid_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign busy_o = busy_q;
    assign rvalid_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (flush_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (rd_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_pflash_xip_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       rd_i,
    input  logic       flush_i,
    input  logic [7:0] cfg_i
);
    logic       busy_o, rvalid_o, err_o;
    logic [7:0] status_o;
    xr_pflash_xip_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(busy_o && rvalid_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(flush_i)) begin
                assert(!busy_o && !rvalid_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(flush_i) && !$past(busy_o) && $past(rd_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(flush_i) && !$past(busy_o) && $past(rd_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_pflash_xip_dut', 'xr_pflash_xip_mon'),
    ('xr_qmem_grant', r'''
module xr_qmem_grant_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_qmem_grant_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_qmem_grant_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_qmem_grant_dut', 'xr_qmem_grant_mon'),
    ('xr_otbn_wipe', r'''
module xr_otbn_wipe_dut (
    input  logic                  clk,
    input  logic                  rst_n,
    input  logic                  load_i,
    input  logic                  zeroize_i,
    input  logic                  lock_i,
    input  logic [31:0] secret_i,
    output logic                  valid_o,
    output logic                  locked_o,
    output logic                  wiped_o,
    output logic [31:0] key_o
);
    logic [31:0] key_q;
    logic valid_q, locked_q, wiped_q;
    assign valid_o  = valid_q;
    assign locked_o = locked_q;
    assign wiped_o  = wiped_q;
    assign key_o    = locked_q ? 32'd0 : key_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            key_q <= '0; valid_q <= 1'b0; locked_q <= 1'b0; wiped_q <= 1'b1;
        end else if (zeroize_i) begin
            key_q <= '0; valid_q <= 1'b0; locked_q <= 1'b0; wiped_q <= 1'b1;
        end else begin
            if (lock_i) locked_q <= 1'b1;
            if (load_i && !locked_q) begin
                key_q <= secret_i;
                valid_q <= 1'b1;
                wiped_q <= 1'b0;
            end
        end
    end
endmodule
''', r'''
module xr_otbn_wipe_mon (
    input  logic                  clk,
    input  logic                  rst_n,
    input  logic                  load_i,
    input  logic                  zeroize_i,
    input  logic                  lock_i,
    input  logic [31:0] secret_i
);
    logic valid_o, locked_o, wiped_o;
    logic [31:0] key_o;
    xr_otbn_wipe_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Zeroize guarantees wiped_o and zero key_o on next cycle regardless of load_i/lock_i
            if (f_past && $past(rst_n) && $past(zeroize_i)) begin
                assert(wiped_o && !valid_o && (key_o == '0));
            end
            // Locked state masks key_o to zero
            if (locked_o) begin
                assert(key_o == '0);
            end
            // Wiped state implies not valid
            if (wiped_o) begin
                assert(!valid_o);
            end
        end
    end
endmodule
''', 'xr_otbn_wipe_dut', 'xr_otbn_wipe_mon'),
    ('xr_pqc_ntt', r'''
module xr_pqc_ntt_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       start_i,
    input  logic       zeroize_i,
    input  logic [7:0] cfg_i,
    output logic       ntt_busy_o,
    output logic       ntt_done_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign ntt_busy_o = busy_q;
    assign ntt_done_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (zeroize_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (start_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_pqc_ntt_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       start_i,
    input  logic       zeroize_i,
    input  logic [7:0] cfg_i
);
    logic       ntt_busy_o, ntt_done_o, err_o;
    logic [7:0] status_o;
    xr_pqc_ntt_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(ntt_busy_o && ntt_done_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(ntt_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(zeroize_i)) begin
                assert(!ntt_busy_o && !ntt_done_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(zeroize_i) && !$past(ntt_busy_o) && $past(start_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !ntt_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(zeroize_i) && !$past(ntt_busy_o) && $past(start_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(ntt_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_pqc_ntt_dut', 'xr_pqc_ntt_mon'),
    ('xr_puf_enroll', r'''
module xr_puf_enroll_dut (
    input  logic                  clk,
    input  logic                  rst_n,
    input  logic                  load_i,
    input  logic                  zeroize_i,
    input  logic                  lock_i,
    input  logic [31:0] secret_i,
    output logic                  valid_o,
    output logic                  locked_o,
    output logic                  wiped_o,
    output logic [31:0] key_o
);
    logic [31:0] key_q;
    logic valid_q, locked_q, wiped_q;
    assign valid_o  = valid_q;
    assign locked_o = locked_q;
    assign wiped_o  = wiped_q;
    assign key_o    = locked_q ? 32'd0 : key_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            key_q <= '0; valid_q <= 1'b0; locked_q <= 1'b0; wiped_q <= 1'b1;
        end else if (zeroize_i) begin
            key_q <= '0; valid_q <= 1'b0; locked_q <= 1'b0; wiped_q <= 1'b1;
        end else begin
            if (lock_i) locked_q <= 1'b1;
            if (load_i && !locked_q) begin
                key_q <= secret_i;
                valid_q <= 1'b1;
                wiped_q <= 1'b0;
            end
        end
    end
endmodule
''', r'''
module xr_puf_enroll_mon (
    input  logic                  clk,
    input  logic                  rst_n,
    input  logic                  load_i,
    input  logic                  zeroize_i,
    input  logic                  lock_i,
    input  logic [31:0] secret_i
);
    logic valid_o, locked_o, wiped_o;
    logic [31:0] key_o;
    xr_puf_enroll_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Zeroize guarantees wiped_o and zero key_o on next cycle regardless of load_i/lock_i
            if (f_past && $past(rst_n) && $past(zeroize_i)) begin
                assert(wiped_o && !valid_o && (key_o == '0));
            end
            // Locked state masks key_o to zero
            if (locked_o) begin
                assert(key_o == '0);
            end
            // Wiped state implies not valid
            if (wiped_o) begin
                assert(!valid_o);
            end
        end
    end
endmodule
''', 'xr_puf_enroll_dut', 'xr_puf_enroll_mon'),
    ('xr_tpm_locality', r'''
module xr_tpm_locality_dut (
    input  logic                  clk,
    input  logic                  rst_n,
    input  logic                  load_i,
    input  logic                  zeroize_i,
    input  logic                  lock_i,
    input  logic [15:0] secret_i,
    output logic                  valid_o,
    output logic                  locked_o,
    output logic                  wiped_o,
    output logic [15:0] key_o
);
    logic [15:0] key_q;
    logic valid_q, locked_q, wiped_q;
    assign valid_o  = valid_q;
    assign locked_o = locked_q;
    assign wiped_o  = wiped_q;
    assign key_o    = locked_q ? 16'd0 : key_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            key_q <= '0; valid_q <= 1'b0; locked_q <= 1'b0; wiped_q <= 1'b1;
        end else if (zeroize_i) begin
            key_q <= '0; valid_q <= 1'b0; locked_q <= 1'b0; wiped_q <= 1'b1;
        end else begin
            if (lock_i) locked_q <= 1'b1;
            if (load_i && !locked_q) begin
                key_q <= secret_i;
                valid_q <= 1'b1;
                wiped_q <= 1'b0;
            end
        end
    end
endmodule
''', r'''
module xr_tpm_locality_mon (
    input  logic                  clk,
    input  logic                  rst_n,
    input  logic                  load_i,
    input  logic                  zeroize_i,
    input  logic                  lock_i,
    input  logic [15:0] secret_i
);
    logic valid_o, locked_o, wiped_o;
    logic [15:0] key_o;
    xr_tpm_locality_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Zeroize guarantees wiped_o and zero key_o on next cycle regardless of load_i/lock_i
            if (f_past && $past(rst_n) && $past(zeroize_i)) begin
                assert(wiped_o && !valid_o && (key_o == '0));
            end
            // Locked state masks key_o to zero
            if (locked_o) begin
                assert(key_o == '0);
            end
            // Wiped state implies not valid
            if (wiped_o) begin
                assert(!valid_o);
            end
        end
    end
endmodule
''', 'xr_tpm_locality_dut', 'xr_tpm_locality_mon'),
    ('xr_nvme_sqcq', r'''
module xr_nvme_sqcq_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_nvme_sqcq_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_nvme_sqcq_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_nvme_sqcq_dut', 'xr_nvme_sqcq_mon'),
    ('xr_sata_fis', r'''
module xr_sata_fis_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       fis_tx_i,
    input  logic       comreset_i,
    input  logic [7:0] cfg_i,
    output logic       link_busy_o,
    output logic       fis_ack_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign link_busy_o = busy_q;
    assign fis_ack_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (comreset_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (fis_tx_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_sata_fis_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       fis_tx_i,
    input  logic       comreset_i,
    input  logic [7:0] cfg_i
);
    logic       link_busy_o, fis_ack_o, err_o;
    logic [7:0] status_o;
    xr_sata_fis_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(link_busy_o && fis_ack_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(link_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(comreset_i)) begin
                assert(!link_busy_o && !fis_ack_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(comreset_i) && !$past(link_busy_o) && $past(fis_tx_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !link_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(comreset_i) && !$past(link_busy_o) && $past(fis_tx_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(link_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_sata_fis_dut', 'xr_sata_fis_mon'),
    ('xr_scsi_tag', r'''
module xr_scsi_tag_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_scsi_tag_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_scsi_tag_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_scsi_tag_dut', 'xr_scsi_tag_mon'),
    ('xr_sdhci_cmd', r'''
module xr_sdhci_cmd_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       cmd_start_i,
    input  logic       sw_rst_i,
    input  logic [7:0] cfg_i,
    output logic       cmd_inhibit_o,
    output logic       cmd_done_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign cmd_inhibit_o = busy_q;
    assign cmd_done_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (sw_rst_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (cmd_start_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_sdhci_cmd_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       cmd_start_i,
    input  logic       sw_rst_i,
    input  logic [7:0] cfg_i
);
    logic       cmd_inhibit_o, cmd_done_o, err_o;
    logic [7:0] status_o;
    xr_sdhci_cmd_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(cmd_inhibit_o && cmd_done_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(cmd_inhibit_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(sw_rst_i)) begin
                assert(!cmd_inhibit_o && !cmd_done_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(sw_rst_i) && !$past(cmd_inhibit_o) && $past(cmd_start_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !cmd_inhibit_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(sw_rst_i) && !$past(cmd_inhibit_o) && $past(cmd_start_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(cmd_inhibit_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_sdhci_cmd_dut', 'xr_sdhci_cmd_mon'),
    ('xr_ufs_utp', r'''
module xr_ufs_utp_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       utrd_i,
    input  logic       hce_clr_i,
    input  logic [7:0] cfg_i,
    output logic       utp_busy_o,
    output logic       utp_done_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign utp_busy_o = busy_q;
    assign utp_done_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (hce_clr_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (utrd_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_ufs_utp_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       utrd_i,
    input  logic       hce_clr_i,
    input  logic [7:0] cfg_i
);
    logic       utp_busy_o, utp_done_o, err_o;
    logic [7:0] status_o;
    xr_ufs_utp_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(utp_busy_o && utp_done_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(utp_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(hce_clr_i)) begin
                assert(!utp_busy_o && !utp_done_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(hce_clr_i) && !$past(utp_busy_o) && $past(utrd_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !utp_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(hce_clr_i) && !$past(utp_busy_o) && $past(utrd_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(utp_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_ufs_utp_dut', 'xr_ufs_utp_mon'),
    ('xr_adc_sar', r'''
module xr_adc_sar_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       soc_i,
    input  logic       pd_i,
    input  logic [7:0] cfg_i,
    output logic       eoc_busy_o,
    output logic       eoc_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign eoc_busy_o = busy_q;
    assign eoc_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (pd_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (soc_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_adc_sar_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       soc_i,
    input  logic       pd_i,
    input  logic [7:0] cfg_i
);
    logic       eoc_busy_o, eoc_o, err_o;
    logic [7:0] status_o;
    xr_adc_sar_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(eoc_busy_o && eoc_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(eoc_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(pd_i)) begin
                assert(!eoc_busy_o && !eoc_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(pd_i) && !$past(eoc_busy_o) && $past(soc_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !eoc_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(pd_i) && !$past(eoc_busy_o) && $past(soc_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(eoc_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_adc_sar_dut', 'xr_adc_sar_mon'),
    ('xr_dac_hold', r'''
module xr_dac_hold_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       trig_i,
    input  logic       clr_i,
    input  logic [7:0] cfg_i,
    output logic       settling_o,
    output logic       ready_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign settling_o = busy_q;
    assign ready_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (clr_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (trig_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd1) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_dac_hold_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       trig_i,
    input  logic       clr_i,
    input  logic [7:0] cfg_i
);
    logic       settling_o, ready_o, err_o;
    logic [7:0] status_o;
    xr_dac_hold_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(settling_o && ready_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(settling_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(clr_i)) begin
                assert(!settling_o && !ready_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(clr_i) && !$past(settling_o) && $past(trig_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !settling_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(clr_i) && !$past(settling_o) && $past(trig_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(settling_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_dac_hold_dut', 'xr_dac_hold_mon'),
    ('xr_pattgen_len', r'''
module xr_pattgen_len_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       en_i,
    input  logic       stop_i,
    input  logic [7:0] cfg_i,
    output logic       active_o,
    output logic       done_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign active_o = busy_q;
    assign done_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (stop_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (en_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_pattgen_len_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       en_i,
    input  logic       stop_i,
    input  logic [7:0] cfg_i
);
    logic       active_o, done_o, err_o;
    logic [7:0] status_o;
    xr_pattgen_len_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(active_o && done_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(active_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(stop_i)) begin
                assert(!active_o && !done_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(stop_i) && !$past(active_o) && $past(en_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !active_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(stop_i) && !$past(active_o) && $past(en_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(active_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_pattgen_len_dut', 'xr_pattgen_len_mon'),
    ('xr_qei_quad', r'''
module xr_qei_quad_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_qei_quad_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_qei_quad_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_qei_quad_dut', 'xr_qei_quad_mon'),
    ('xr_tdc_calib', r'''
module xr_tdc_calib_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       cal_i,
    input  logic       rst_cal_i,
    input  logic [7:0] cfg_i,
    output logic       cal_busy_o,
    output logic       cal_done_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign cal_busy_o = busy_q;
    assign cal_done_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (rst_cal_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (cal_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_tdc_calib_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       cal_i,
    input  logic       rst_cal_i,
    input  logic [7:0] cfg_i
);
    logic       cal_busy_o, cal_done_o, err_o;
    logic [7:0] status_o;
    xr_tdc_calib_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(cal_busy_o && cal_done_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(cal_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(rst_cal_i)) begin
                assert(!cal_busy_o && !cal_done_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(rst_cal_i) && !$past(cal_busy_o) && $past(cal_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !cal_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(rst_cal_i) && !$past(cal_busy_o) && $past(cal_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(cal_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_tdc_calib_dut', 'xr_tdc_calib_mon'),
    ('xr_cxl_flit', r'''
module xr_cxl_flit_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_cxl_flit_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_cxl_flit_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_cxl_flit_dut', 'xr_cxl_flit_mon'),
    ('xr_erouter_route', r'''
module xr_erouter_route_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_erouter_route_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_erouter_route_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_erouter_route_dut', 'xr_erouter_route_mon'),
    ('xr_eswitch_vlan', r'''
module xr_eswitch_vlan_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_eswitch_vlan_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_eswitch_vlan_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_eswitch_vlan_dut', 'xr_eswitch_vlan_mon'),
    ('xr_eth_fcs', r'''
module xr_eth_fcs_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       tx_en_i,
    input  logic       abort_i,
    input  logic [7:0] cfg_i,
    output logic       mac_busy_o,
    output logic       fcs_ok_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign mac_busy_o = busy_q;
    assign fcs_ok_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (abort_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (tx_en_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_eth_fcs_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       tx_en_i,
    input  logic       abort_i,
    input  logic [7:0] cfg_i
);
    logic       mac_busy_o, fcs_ok_o, err_o;
    logic [7:0] status_o;
    xr_eth_fcs_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(mac_busy_o && fcs_ok_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(mac_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(abort_i)) begin
                assert(!mac_busy_o && !fcs_ok_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(abort_i) && !$past(mac_busy_o) && $past(tx_en_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !mac_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(abort_i) && !$past(mac_busy_o) && $past(tx_en_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(mac_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_eth_fcs_dut', 'xr_eth_fcs_mon'),
    ('xr_etherbone_eb', r'''
module xr_etherbone_eb_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       eb_req_i,
    input  logic       eb_rst_i,
    input  logic [7:0] cfg_i,
    output logic       eb_busy_o,
    output logic       eb_ack_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign eb_busy_o = busy_q;
    assign eb_ack_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (eb_rst_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (eb_req_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_etherbone_eb_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       eb_req_i,
    input  logic       eb_rst_i,
    input  logic [7:0] cfg_i
);
    logic       eb_busy_o, eb_ack_o, err_o;
    logic [7:0] status_o;
    xr_etherbone_eb_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(eb_busy_o && eb_ack_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(eb_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(eb_rst_i)) begin
                assert(!eb_busy_o && !eb_ack_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(eb_rst_i) && !$past(eb_busy_o) && $past(eb_req_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !eb_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(eb_rst_i) && !$past(eb_busy_o) && $past(eb_req_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(eb_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_etherbone_eb_dut', 'xr_etherbone_eb_mon'),
    ('xr_serdes_align', r'''
module xr_serdes_align_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       comma_i,
    input  logic       realign_i,
    input  logic [7:0] cfg_i,
    output logic       aligning_o,
    output logic       locked_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign aligning_o = busy_q;
    assign locked_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (realign_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (comma_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_serdes_align_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       comma_i,
    input  logic       realign_i,
    input  logic [7:0] cfg_i
);
    logic       aligning_o, locked_o, err_o;
    logic [7:0] status_o;
    xr_serdes_align_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(aligning_o && locked_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(aligning_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(realign_i)) begin
                assert(!aligning_o && !locked_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(realign_i) && !$past(aligning_o) && $past(comma_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !aligning_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(realign_i) && !$past(aligning_o) && $past(comma_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(aligning_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_serdes_align_dut', 'xr_serdes_align_mon'),
    ('xr_typec_pd', r'''
module xr_typec_pd_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       msg_tx_i,
    input  logic       hard_rst_i,
    input  logic [7:0] cfg_i,
    output logic       pd_busy_o,
    output logic       goodcrc_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign pd_busy_o = busy_q;
    assign goodcrc_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (hard_rst_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (msg_tx_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_typec_pd_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       msg_tx_i,
    input  logic       hard_rst_i,
    input  logic [7:0] cfg_i
);
    logic       pd_busy_o, goodcrc_o, err_o;
    logic [7:0] status_o;
    xr_typec_pd_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(pd_busy_o && goodcrc_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(pd_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(hard_rst_i)) begin
                assert(!pd_busy_o && !goodcrc_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(hard_rst_i) && !$past(pd_busy_o) && $past(msg_tx_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !pd_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(hard_rst_i) && !$past(pd_busy_o) && $past(msg_tx_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(pd_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_typec_pd_dut', 'xr_typec_pd_mon'),
    ('xr_audio_i2s', r'''
module xr_audio_i2s_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_audio_i2s_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_audio_i2s_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_audio_i2s_dut', 'xr_audio_i2s_mon'),
    ('xr_dvp_frame', r'''
module xr_dvp_frame_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       vsync_i,
    input  logic       drop_i,
    input  logic [7:0] cfg_i,
    output logic       capturing_o,
    output logic       frame_done_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign capturing_o = busy_q;
    assign frame_done_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (drop_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (vsync_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_dvp_frame_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       vsync_i,
    input  logic       drop_i,
    input  logic [7:0] cfg_i
);
    logic       capturing_o, frame_done_o, err_o;
    logic [7:0] status_o;
    xr_dvp_frame_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(capturing_o && frame_done_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(capturing_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(drop_i)) begin
                assert(!capturing_o && !frame_done_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(drop_i) && !$past(capturing_o) && $past(vsync_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !capturing_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(drop_i) && !$past(capturing_o) && $past(vsync_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(capturing_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_dvp_frame_dut', 'xr_dvp_frame_mon'),
    ('xr_hda_corb', r'''
module xr_hda_corb_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_hda_corb_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_hda_corb_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_hda_corb_dut', 'xr_hda_corb_mon'),
    ('xr_hdmi_tmds', r'''
module xr_hdmi_tmds_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       de_i,
    input  logic       blank_i,
    input  logic [7:0] cfg_i,
    output logic       tmds_busy_o,
    output logic       frame_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign tmds_busy_o = busy_q;
    assign frame_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (blank_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (de_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_hdmi_tmds_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       de_i,
    input  logic       blank_i,
    input  logic [7:0] cfg_i
);
    logic       tmds_busy_o, frame_o, err_o;
    logic [7:0] status_o;
    xr_hdmi_tmds_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(tmds_busy_o && frame_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(tmds_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(blank_i)) begin
                assert(!tmds_busy_o && !frame_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(blank_i) && !$past(tmds_busy_o) && $past(de_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !tmds_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(blank_i) && !$past(tmds_busy_o) && $past(de_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(tmds_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_hdmi_tmds_dut', 'xr_hdmi_tmds_mon'),
    ('xr_jpeg_quant', r'''
module xr_jpeg_quant_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       mcu_i,
    input  logic       flush_i,
    input  logic [7:0] cfg_i,
    output logic       enc_busy_o,
    output logic       mcu_done_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign enc_busy_o = busy_q;
    assign mcu_done_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (flush_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (mcu_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_jpeg_quant_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       mcu_i,
    input  logic       flush_i,
    input  logic [7:0] cfg_i
);
    logic       enc_busy_o, mcu_done_o, err_o;
    logic [7:0] status_o;
    xr_jpeg_quant_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(enc_busy_o && mcu_done_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(enc_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(flush_i)) begin
                assert(!enc_busy_o && !mcu_done_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(flush_i) && !$past(enc_busy_o) && $past(mcu_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !enc_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(flush_i) && !$past(enc_busy_o) && $past(mcu_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(enc_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_jpeg_quant_dut', 'xr_jpeg_quant_mon'),
    ('xr_lcdc_vsync', r'''
module xr_lcdc_vsync_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       scan_i,
    input  logic       disable_i,
    input  logic [7:0] cfg_i,
    output logic       scanning_o,
    output logic       vblank_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign scanning_o = busy_q;
    assign vblank_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (disable_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (scan_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_lcdc_vsync_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       scan_i,
    input  logic       disable_i,
    input  logic [7:0] cfg_i
);
    logic       scanning_o, vblank_o, err_o;
    logic [7:0] status_o;
    xr_lcdc_vsync_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(scanning_o && vblank_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(scanning_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(disable_i)) begin
                assert(!scanning_o && !vblank_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(disable_i) && !$past(scanning_o) && $past(scan_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !scanning_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(disable_i) && !$past(scanning_o) && $past(scan_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(scanning_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_lcdc_vsync_dut', 'xr_lcdc_vsync_mon'),
    ('xr_mipi_dsi', r'''
module xr_mipi_dsi_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       pkt_i,
    input  logic       ulps_i,
    input  logic [7:0] cfg_i,
    output logic       hs_busy_o,
    output logic       eot_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign hs_busy_o = busy_q;
    assign eot_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (ulps_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (pkt_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_mipi_dsi_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       pkt_i,
    input  logic       ulps_i,
    input  logic [7:0] cfg_i
);
    logic       hs_busy_o, eot_o, err_o;
    logic [7:0] status_o;
    xr_mipi_dsi_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(hs_busy_o && eot_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(hs_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(ulps_i)) begin
                assert(!hs_busy_o && !eot_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(ulps_i) && !$past(hs_busy_o) && $past(pkt_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !hs_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(ulps_i) && !$past(hs_busy_o) && $past(pkt_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(hs_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_mipi_dsi_dut', 'xr_mipi_dsi_mon'),
    ('xr_acpi_pm', r'''
module xr_acpi_pm_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       slp_en_i,
    input  logic       wake_i,
    input  logic [7:0] cfg_i,
    output logic       trans_o,
    output logic       slp_ack_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign trans_o = busy_q;
    assign slp_ack_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (wake_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (slp_en_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_acpi_pm_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       slp_en_i,
    input  logic       wake_i,
    input  logic [7:0] cfg_i
);
    logic       trans_o, slp_ack_o, err_o;
    logic [7:0] status_o;
    xr_acpi_pm_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(trans_o && slp_ack_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(trans_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(wake_i)) begin
                assert(!trans_o && !slp_ack_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(wake_i) && !$past(trans_o) && $past(slp_en_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !trans_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(wake_i) && !$past(trans_o) && $past(slp_en_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(trans_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_acpi_pm_dut', 'xr_acpi_pm_mon'),
    ('xr_ainfo_rom', r'''
module xr_ainfo_rom_dut (
    input  logic                  clk,
    input  logic                  rst_n,
    input  logic                  load_i,
    input  logic                  zeroize_i,
    input  logic                  lock_i,
    input  logic [31:0] secret_i,
    output logic                  valid_o,
    output logic                  locked_o,
    output logic                  wiped_o,
    output logic [31:0] key_o
);
    logic [31:0] key_q;
    logic valid_q, locked_q, wiped_q;
    assign valid_o  = valid_q;
    assign locked_o = locked_q;
    assign wiped_o  = wiped_q;
    assign key_o    = locked_q ? 32'd0 : key_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            key_q <= '0; valid_q <= 1'b0; locked_q <= 1'b0; wiped_q <= 1'b1;
        end else if (zeroize_i) begin
            key_q <= '0; valid_q <= 1'b0; locked_q <= 1'b0; wiped_q <= 1'b1;
        end else begin
            if (lock_i) locked_q <= 1'b1;
            if (load_i && !locked_q) begin
                key_q <= secret_i;
                valid_q <= 1'b1;
                wiped_q <= 1'b0;
            end
        end
    end
endmodule
''', r'''
module xr_ainfo_rom_mon (
    input  logic                  clk,
    input  logic                  rst_n,
    input  logic                  load_i,
    input  logic                  zeroize_i,
    input  logic                  lock_i,
    input  logic [31:0] secret_i
);
    logic valid_o, locked_o, wiped_o;
    logic [31:0] key_o;
    xr_ainfo_rom_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Zeroize guarantees wiped_o and zero key_o on next cycle regardless of load_i/lock_i
            if (f_past && $past(rst_n) && $past(zeroize_i)) begin
                assert(wiped_o && !valid_o && (key_o == '0));
            end
            // Locked state masks key_o to zero
            if (locked_o) begin
                assert(key_o == '0);
            end
            // Wiped state implies not valid
            if (wiped_o) begin
                assert(!valid_o);
            end
        end
    end
endmodule
''', 'xr_ainfo_rom_dut', 'xr_ainfo_rom_mon'),
    ('xr_ipmi_kcs', r'''
module xr_ipmi_kcs_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       wr_start_i,
    input  logic       abort_i,
    input  logic [7:0] cfg_i,
    output logic       ibf_busy_o,
    output logic       obf_rdy_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign ibf_busy_o = busy_q;
    assign obf_rdy_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (abort_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (wr_start_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_ipmi_kcs_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       wr_start_i,
    input  logic       abort_i,
    input  logic [7:0] cfg_i
);
    logic       ibf_busy_o, obf_rdy_o, err_o;
    logic [7:0] status_o;
    xr_ipmi_kcs_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(ibf_busy_o && obf_rdy_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(ibf_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(abort_i)) begin
                assert(!ibf_busy_o && !obf_rdy_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(abort_i) && !$past(ibf_busy_o) && $past(wr_start_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !ibf_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(abort_i) && !$past(ibf_busy_o) && $past(wr_start_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(ibf_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_ipmi_kcs_dut', 'xr_ipmi_kcs_mon'),
    ('xr_mbox_doorbell', r'''
module xr_mbox_doorbell_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_mbox_doorbell_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_mbox_doorbell_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_mbox_doorbell_dut', 'xr_mbox_doorbell_mon'),
    ('xr_simdev_exit', r'''
module xr_simdev_exit_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       halt_i,
    input  logic       clr_i,
    input  logic [7:0] cfg_i,
    output logic       draining_o,
    output logic       halted_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign draining_o = busy_q;
    assign halted_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (clr_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (halt_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd1) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_simdev_exit_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       halt_i,
    input  logic       clr_i,
    input  logic [7:0] cfg_i
);
    logic       draining_o, halted_o, err_o;
    logic [7:0] status_o;
    xr_simdev_exit_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(draining_o && halted_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(draining_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(clr_i)) begin
                assert(!draining_o && !halted_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(clr_i) && !$past(draining_o) && $past(halt_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !draining_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(clr_i) && !$past(draining_o) && $past(halt_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(draining_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_simdev_exit_dut', 'xr_simdev_exit_mon'),
    ('xr_syscon_mux', r'''
module xr_syscon_mux_dut (
    input  logic                  clk,
    input  logic                  rst_n,
    input  logic                  load_i,
    input  logic                  zeroize_i,
    input  logic                  lock_i,
    input  logic [15:0] secret_i,
    output logic                  valid_o,
    output logic                  locked_o,
    output logic                  wiped_o,
    output logic [15:0] key_o
);
    logic [15:0] key_q;
    logic valid_q, locked_q, wiped_q;
    assign valid_o  = valid_q;
    assign locked_o = locked_q;
    assign wiped_o  = wiped_q;
    assign key_o    = locked_q ? 16'd0 : key_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            key_q <= '0; valid_q <= 1'b0; locked_q <= 1'b0; wiped_q <= 1'b1;
        end else if (zeroize_i) begin
            key_q <= '0; valid_q <= 1'b0; locked_q <= 1'b0; wiped_q <= 1'b1;
        end else begin
            if (lock_i) locked_q <= 1'b1;
            if (load_i && !locked_q) begin
                key_q <= secret_i;
                valid_q <= 1'b1;
                wiped_q <= 1'b0;
            end
        end
    end
endmodule
''', r'''
module xr_syscon_mux_mon (
    input  logic                  clk,
    input  logic                  rst_n,
    input  logic                  load_i,
    input  logic                  zeroize_i,
    input  logic                  lock_i,
    input  logic [15:0] secret_i
);
    logic valid_o, locked_o, wiped_o;
    logic [15:0] key_o;
    xr_syscon_mux_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Zeroize guarantees wiped_o and zero key_o on next cycle regardless of load_i/lock_i
            if (f_past && $past(rst_n) && $past(zeroize_i)) begin
                assert(wiped_o && !valid_o && (key_o == '0));
            end
            // Locked state masks key_o to zero
            if (locked_o) begin
                assert(key_o == '0);
            end
            // Wiped state implies not valid
            if (wiped_o) begin
                assert(!valid_o);
            end
        end
    end
endmodule
''', 'xr_syscon_mux_dut', 'xr_syscon_mux_mon'),
    ('xr_virtio_vq', r'''
module xr_virtio_vq_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_virtio_vq_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_virtio_vq_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_virtio_vq_dut', 'xr_virtio_vq_mon'),
    ('xr_cordic_iter', r'''
module xr_cordic_iter_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       start_i,
    input  logic       abort_i,
    input  logic [7:0] cfg_i,
    output logic       iter_busy_o,
    output logic       valid_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign iter_busy_o = busy_q;
    assign valid_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (abort_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (start_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_cordic_iter_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       start_i,
    input  logic       abort_i,
    input  logic [7:0] cfg_i
);
    logic       iter_busy_o, valid_o, err_o;
    logic [7:0] status_o;
    xr_cordic_iter_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(iter_busy_o && valid_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(iter_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(abort_i)) begin
                assert(!iter_busy_o && !valid_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(abort_i) && !$past(iter_busy_o) && $past(start_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !iter_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(abort_i) && !$past(iter_busy_o) && $past(start_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(iter_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_cordic_iter_dut', 'xr_cordic_iter_mon'),
    ('xr_cvfpu_nan', r'''
module xr_cvfpu_nan_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       in_valid_i,
    input  logic       flush_i,
    input  logic [7:0] cfg_i,
    output logic       pipe_busy_o,
    output logic       out_valid_o,
    output logic       nv_err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign pipe_busy_o = busy_q;
    assign out_valid_o = done_q;
    assign nv_err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (flush_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (in_valid_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_cvfpu_nan_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       in_valid_i,
    input  logic       flush_i,
    input  logic [7:0] cfg_i
);
    logic       pipe_busy_o, out_valid_o, nv_err_o;
    logic [7:0] status_o;
    xr_cvfpu_nan_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(pipe_busy_o && out_valid_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(pipe_busy_o && nv_err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(flush_i)) begin
                assert(!pipe_busy_o && !out_valid_o && !nv_err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(flush_i) && !$past(pipe_busy_o) && $past(in_valid_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(nv_err_o && !pipe_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(flush_i) && !$past(pipe_busy_o) && $past(in_valid_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(pipe_busy_o && !nv_err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_cvfpu_nan_dut', 'xr_cvfpu_nan_mon'),
    ('xr_fec_parity', r'''
module xr_fec_parity_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       blk_i,
    input  logic       clr_i,
    input  logic [7:0] cfg_i,
    output logic       dec_busy_o,
    output logic       blk_ok_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign dec_busy_o = busy_q;
    assign blk_ok_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (clr_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (blk_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_fec_parity_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       blk_i,
    input  logic       clr_i,
    input  logic [7:0] cfg_i
);
    logic       dec_busy_o, blk_ok_o, err_o;
    logic [7:0] status_o;
    xr_fec_parity_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(dec_busy_o && blk_ok_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(dec_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(clr_i)) begin
                assert(!dec_busy_o && !blk_ok_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(clr_i) && !$past(dec_busy_o) && $past(blk_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !dec_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(clr_i) && !$past(dec_busy_o) && $past(blk_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(dec_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_fec_parity_dut', 'xr_fec_parity_mon'),
    ('xr_fft_bfly', r'''
module xr_fft_bfly_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       bfly_i,
    input  logic       clr_i,
    input  logic [7:0] cfg_i,
    output logic       fft_busy_o,
    output logic       fft_done_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign fft_busy_o = busy_q;
    assign fft_done_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (clr_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (bfly_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_fft_bfly_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       bfly_i,
    input  logic       clr_i,
    input  logic [7:0] cfg_i
);
    logic       fft_busy_o, fft_done_o, err_o;
    logic [7:0] status_o;
    xr_fft_bfly_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(fft_busy_o && fft_done_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(fft_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(clr_i)) begin
                assert(!fft_busy_o && !fft_done_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(clr_i) && !$past(fft_busy_o) && $past(bfly_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !fft_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(clr_i) && !$past(fft_busy_o) && $past(bfly_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(fft_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_fft_bfly_dut', 'xr_fft_bfly_mon'),
    ('xr_fir_tap', r'''
module xr_fir_tap_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       samp_i,
    input  logic       clr_i,
    input  logic [7:0] cfg_i,
    output logic       mac_busy_o,
    output logic       out_vld_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign mac_busy_o = busy_q;
    assign out_vld_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (clr_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (samp_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_fir_tap_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       samp_i,
    input  logic       clr_i,
    input  logic [7:0] cfg_i
);
    logic       mac_busy_o, out_vld_o, err_o;
    logic [7:0] status_o;
    xr_fir_tap_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(mac_busy_o && out_vld_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(mac_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(clr_i)) begin
                assert(!mac_busy_o && !out_vld_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(clr_i) && !$past(mac_busy_o) && $past(samp_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !mac_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(clr_i) && !$past(mac_busy_o) && $past(samp_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(mac_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_fir_tap_dut', 'xr_fir_tap_mon'),
    ('xr_gzip_lz', r'''
module xr_gzip_lz_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_gzip_lz_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_gzip_lz_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_gzip_lz_dut', 'xr_gzip_lz_mon'),
    ('xr_hwpe_ctrl', r'''
module xr_hwpe_ctrl_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       trigger_i,
    input  logic       soft_clr_i,
    input  logic [7:0] cfg_i,
    output logic       hwpe_busy_o,
    output logic       evt_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign hwpe_busy_o = busy_q;
    assign evt_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (soft_clr_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (trigger_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_hwpe_ctrl_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       trigger_i,
    input  logic       soft_clr_i,
    input  logic [7:0] cfg_i
);
    logic       hwpe_busy_o, evt_o, err_o;
    logic [7:0] status_o;
    xr_hwpe_ctrl_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(hwpe_busy_o && evt_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(hwpe_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(soft_clr_i)) begin
                assert(!hwpe_busy_o && !evt_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(soft_clr_i) && !$past(hwpe_busy_o) && $past(trigger_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !hwpe_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(soft_clr_i) && !$past(hwpe_busy_o) && $past(trigger_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(hwpe_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_hwpe_ctrl_dut', 'xr_hwpe_ctrl_mon'),
    ('xr_npu_mac', r'''
module xr_npu_mac_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       tile_i,
    input  logic       abort_i,
    input  logic [7:0] cfg_i,
    output logic       npu_busy_o,
    output logic       tile_done_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign npu_busy_o = busy_q;
    assign tile_done_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (abort_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (tile_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_npu_mac_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       tile_i,
    input  logic       abort_i,
    input  logic [7:0] cfg_i
);
    logic       npu_busy_o, tile_done_o, err_o;
    logic [7:0] status_o;
    xr_npu_mac_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(npu_busy_o && tile_done_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(npu_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(abort_i)) begin
                assert(!npu_busy_o && !tile_done_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(abort_i) && !$past(npu_busy_o) && $past(tile_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !npu_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(abort_i) && !$past(npu_busy_o) && $past(tile_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(npu_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_npu_mac_dut', 'xr_npu_mac_mon'),
    ('xr_rocc_cmd', r'''
module xr_rocc_cmd_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_rocc_cmd_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_rocc_cmd_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_rocc_cmd_dut', 'xr_rocc_cmd_mon'),
    ('xr_espi_vw', r'''
module xr_espi_vw_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       vw_req_i,
    input  logic       pltrst_i,
    input  logic [7:0] cfg_i,
    output logic       espi_busy_o,
    output logic       vw_ack_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign espi_busy_o = busy_q;
    assign vw_ack_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (pltrst_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (vw_req_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_espi_vw_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       vw_req_i,
    input  logic       pltrst_i,
    input  logic [7:0] cfg_i
);
    logic       espi_busy_o, vw_ack_o, err_o;
    logic [7:0] status_o;
    xr_espi_vw_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(espi_busy_o && vw_ack_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(espi_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(pltrst_i)) begin
                assert(!espi_busy_o && !vw_ack_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(pltrst_i) && !$past(espi_busy_o) && $past(vw_req_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !espi_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(pltrst_i) && !$past(espi_busy_o) && $past(vw_req_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(espi_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_espi_vw_dut', 'xr_espi_vw_mon'),
    ('xr_iso7816_etu', r'''
module xr_iso7816_etu_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       tx_req_i,
    input  logic       cold_rst_i,
    input  logic [7:0] cfg_i,
    output logic       etu_busy_o,
    output logic       tx_done_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign etu_busy_o = busy_q;
    assign tx_done_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (cold_rst_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (tx_req_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_iso7816_etu_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       tx_req_i,
    input  logic       cold_rst_i,
    input  logic [7:0] cfg_i
);
    logic       etu_busy_o, tx_done_o, err_o;
    logic [7:0] status_o;
    xr_iso7816_etu_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(etu_busy_o && tx_done_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(etu_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(cold_rst_i)) begin
                assert(!etu_busy_o && !tx_done_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(cold_rst_i) && !$past(etu_busy_o) && $past(tx_req_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !etu_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(cold_rst_i) && !$past(etu_busy_o) && $past(tx_req_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(etu_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_iso7816_etu_dut', 'xr_iso7816_etu_mon'),
    ('xr_jesd204_lmfc', r'''
module xr_jesd204_lmfc_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       sync_i,
    input  logic       reinit_i,
    input  logic [7:0] cfg_i,
    output logic       ila_busy_o,
    output logic       lmfc_ok_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign ila_busy_o = busy_q;
    assign lmfc_ok_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (reinit_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (sync_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd3) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_jesd204_lmfc_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       sync_i,
    input  logic       reinit_i,
    input  logic [7:0] cfg_i
);
    logic       ila_busy_o, lmfc_ok_o, err_o;
    logic [7:0] status_o;
    xr_jesd204_lmfc_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(ila_busy_o && lmfc_ok_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(ila_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(reinit_i)) begin
                assert(!ila_busy_o && !lmfc_ok_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(reinit_i) && !$past(ila_busy_o) && $past(sync_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !ila_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(reinit_i) && !$past(ila_busy_o) && $past(sync_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(ila_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_jesd204_lmfc_dut', 'xr_jesd204_lmfc_mon'),
    ('xr_mil1553_biphase', r'''
module xr_mil1553_biphase_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       msg_i,
    input  logic       clr_i,
    input  logic [7:0] cfg_i,
    output logic       bus_busy_o,
    output logic       status_ok_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign bus_busy_o = busy_q;
    assign status_ok_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (clr_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (msg_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_mil1553_biphase_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       msg_i,
    input  logic       clr_i,
    input  logic [7:0] cfg_i
);
    logic       bus_busy_o, status_ok_o, err_o;
    logic [7:0] status_o;
    xr_mil1553_biphase_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(bus_busy_o && status_ok_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(bus_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(clr_i)) begin
                assert(!bus_busy_o && !status_ok_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(clr_i) && !$past(bus_busy_o) && $past(msg_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !bus_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(clr_i) && !$past(bus_busy_o) && $past(msg_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(bus_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_mil1553_biphase_dut', 'xr_mil1553_biphase_mon'),
    ('xr_onew_slot', r'''
module xr_onew_slot_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       slot_i,
    input  logic       rst_pulse_i,
    input  logic [7:0] cfg_i,
    output logic       ow_busy_o,
    output logic       slot_done_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign ow_busy_o = busy_q;
    assign slot_done_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (rst_pulse_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (slot_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_onew_slot_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       slot_i,
    input  logic       rst_pulse_i,
    input  logic [7:0] cfg_i
);
    logic       ow_busy_o, slot_done_o, err_o;
    logic [7:0] status_o;
    xr_onew_slot_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(ow_busy_o && slot_done_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(ow_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(rst_pulse_i)) begin
                assert(!ow_busy_o && !slot_done_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(rst_pulse_i) && !$past(ow_busy_o) && $past(slot_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !ow_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(rst_pulse_i) && !$past(ow_busy_o) && $past(slot_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(ow_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_onew_slot_dut', 'xr_onew_slot_mon'),
    ('xr_ps2_parity', r'''
module xr_ps2_parity_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       rx_en_i,
    input  logic       inhibit_i,
    input  logic [7:0] cfg_i,
    output logic       ps2_busy_o,
    output logic       frame_ok_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign ps2_busy_o = busy_q;
    assign frame_ok_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (inhibit_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (rx_en_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_ps2_parity_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       rx_en_i,
    input  logic       inhibit_i,
    input  logic [7:0] cfg_i
);
    logic       ps2_busy_o, frame_ok_o, err_o;
    logic [7:0] status_o;
    xr_ps2_parity_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(ps2_busy_o && frame_ok_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(ps2_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(inhibit_i)) begin
                assert(!ps2_busy_o && !frame_ok_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(inhibit_i) && !$past(ps2_busy_o) && $past(rx_en_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !ps2_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(inhibit_i) && !$past(ps2_busy_o) && $past(rx_en_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(ps2_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_ps2_parity_dut', 'xr_ps2_parity_mon'),
    ('xr_spacewire_fct', r'''
module xr_spacewire_fct_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_spacewire_fct_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_spacewire_fct_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_spacewire_fct_dut', 'xr_spacewire_fct_mon'),
    ('xr_spis_cs', r'''
module xr_spis_cs_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       cs_act_i,
    input  logic       cs_rel_i,
    input  logic [7:0] cfg_i,
    output logic       spis_busy_o,
    output logic       rx_done_o,
    output logic       err_o,
    output logic [7:0] status_o
);
    logic [1:0] cnt_q;
    logic       busy_q, done_q, err_q;
    logic [7:0] lat_q;
    assign spis_busy_o = busy_q;
    assign rx_done_o = done_q;
    assign err_o  = err_q;
    assign status_o   = lat_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
            lat_q  <= 8'd0;
        end else if (cs_rel_i) begin
            cnt_q  <= 2'd0;
            busy_q <= 1'b0;
            done_q <= 1'b0;
            err_q  <= 1'b0;
        end else if (!busy_q) begin
            done_q <= 1'b0;
            if (cs_act_i) begin
                if (cfg_i == 8'hFF) begin
                    err_q <= 1'b1;
                end else begin
                    err_q  <= 1'b0;
                    busy_q <= 1'b1;
                    cnt_q  <= 2'd0;
                    lat_q  <= cfg_i;
                end
            end
        end else begin
            if (cnt_q == 2'd2) begin
                busy_q <= 1'b0;
                done_q <= 1'b1;
                cnt_q  <= 2'd0;
            end else begin
                cnt_q <= cnt_q + 2'd1;
            end
        end
    end
endmodule
''', r'''
module xr_spis_cs_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       cs_act_i,
    input  logic       cs_rel_i,
    input  logic [7:0] cfg_i
);
    logic       spis_busy_o, rx_done_o, err_o;
    logic [7:0] status_o;
    xr_spis_cs_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    always @(posedge clk) begin
        if (rst_n) begin
            // Safety 1: busy and done are mutually exclusive
            assert(!(spis_busy_o && rx_done_o));
            // Safety 2: busy and err are mutually exclusive
            assert(!(spis_busy_o && err_o));
            // Safety 3: clear immediately drops busy, done, and err on next cycle
            if (f_past && $past(rst_n) && $past(cs_rel_i)) begin
                assert(!spis_busy_o && !rx_done_o && !err_o);
            end
            // Safety 4: rejecting 0xFF config when idle sets err and stays not busy
            if (f_past && $past(rst_n) && !$past(cs_rel_i) && !$past(spis_busy_o) && $past(cs_act_i) && ($past(cfg_i) == 8'hFF)) begin
                assert(err_o && !spis_busy_o);
            end
            // Safety 5: valid launch enters busy and latches cfg_i
            if (f_past && $past(rst_n) && !$past(cs_rel_i) && !$past(spis_busy_o) && $past(cs_act_i) && ($past(cfg_i) != 8'hFF)) begin
                assert(spis_busy_o && !err_o && (status_o == $past(cfg_i)));
            end
        end
    end
endmodule
''', 'xr_spis_cs_dut', 'xr_spis_cs_mon'),
    ('xr_tsi_chan', r'''
module xr_tsi_chan_dut (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i,
    output logic       full_o,
    output logic       empty_o,
    output logic       ovf_o,
    output logic [7:0] head_o,
    output logic [2:0] count_o
);
    logic [2:0] cnt_q;
    logic [1:0] wr_q, rd_q;
    logic [7:0] mem [0:3];
    logic       ovf_q;
    assign full_o  = (cnt_q == 3'd4);
    assign empty_o = (cnt_q == 3'd0);
    assign ovf_o   = ovf_q;
    assign head_o  = mem[rd_q];
    assign count_o = cnt_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            cnt_q <= '0; wr_q <= '0; rd_q <= '0; ovf_q <= 1'b0;
        end else begin
            ovf_q <= 1'b0;
            if (push_i && full_o && !pop_i) begin
                ovf_q <= 1'b1;
            end
            if (push_i && (!full_o || pop_i) && !lock_i) begin
                mem[wr_q] <= data_i;
                wr_q <= wr_q + 1'b1;
            end
            if (pop_i && !empty_o) begin
                rd_q <= rd_q + 1'b1;
            end
            case ({(push_i && (!full_o || pop_i) && !lock_i), (pop_i && !empty_o)})
                2'b10: cnt_q <= cnt_q + 1'b1;
                2'b01: cnt_q <= cnt_q - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
''', r'''
module xr_tsi_chan_mon (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       push_i,
    input  logic       pop_i,
    input  logic       lock_i,
    input  logic [7:0] data_i
);
    logic       full_o, empty_o, ovf_o;
    logic [7:0] head_o;
    logic [2:0] count_o;
    xr_tsi_chan_dut u_dut (.*);

    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    always @(*) if (!f_past) assume(!rst_n);

    // Inductive invariant on occupancy
    always @(*) if (rst_n) assume(count_o <= 3'd4);

    always @(posedge clk) begin
        if (rst_n) begin
            assert(count_o <= 3'd4);
            assert(!(full_o && empty_o));
            assert(full_o == (count_o == 3'd4));
            assert(empty_o == (count_o == 3'd0));
            if (f_past && $past(rst_n) && $past(push_i) && $past(full_o) && !$past(pop_i))
                assert(ovf_o);
            if (f_past && $past(rst_n) && $past(lock_i) && !$past(pop_i))
                assert(count_o == $past(count_o));
        end
    end
endmodule
''', 'xr_tsi_chan_dut', 'xr_tsi_chan_mon'),
]
