`default_nettype none
module formal_tap (
  input wire clk,
  input wire jtag_tck,
  input wire jtag_tms,
  input wire jtag_tdi
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);

  wire jtag_tdo;
  wire core_regs_valid, core_mem_valid, core_haltreq, core_resumereq, core_ndmreset;
  wire [52:0] core_regs_req;
  wire [68:0] core_mem_req;

  mkRvdbgJtagTop dut (
    .clk             (clk),
    .rst_n           (rst_n),
    .jtag_tck        (jtag_tck),
    .jtag_tms        (jtag_tms),
    .jtag_tdi        (jtag_tdi),
    .jtag_tdo        (jtag_tdo),
    .core_regs_valid (core_regs_valid),
    .core_regs_req   (core_regs_req),
    .core_regs_ready_r(1'b1),
    .core_regs_resp_v(1'b0),
    .core_regs_resp_x(33'd0),
    .core_mem_valid  (core_mem_valid),
    .core_mem_req    (core_mem_req),
    .core_mem_ready_r(1'b1),
    .core_mem_resp_v (1'b0),
    .core_mem_resp_x (33'd0),
    .core_haltreq    (core_haltreq),
    .core_resumereq  (core_resumereq),
    .core_ndmreset   (core_ndmreset),
    .core_status_halted(1'b0)
  );

  // Prove reset invariants & clean debug module inactive state out of reset
  always @(*) assume(jtag_tms == 1'b1);

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt <= f_rst_cnt + 2'd1;
    end else begin
      if (f_rst_cnt == 2'd2) begin
        assert (!core_haltreq);
        assert (!core_resumereq);
        assert (!core_ndmreset);
        assert (!core_regs_valid);
        assert (!core_mem_valid);
      end
    end
  end
endmodule
