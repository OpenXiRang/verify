`timescale 1ns/1ps
module tb_jtag_rvdbg (
  input  logic clk,
  input  logic rst_n,
  input  logic jtag_tck,
  input  logic jtag_tms,
  input  logic jtag_tdi,
  output logic jtag_tdo
);
  wire        core_regs_valid;
  wire [52:0] core_regs_req;
  wire        core_mem_valid;
  wire [68:0] core_mem_req;
  wire        core_haltreq;
  wire        core_resumereq;
  wire        core_ndmreset;

  reg         core_halted = 1'b0;
  reg         regs_resp_v = 1'b0;
  reg  [32:0] regs_resp   = 33'd0;
  reg         mem_resp_v  = 1'b0;
  reg  [32:0] mem_resp    = 33'd0;

  // Behavioral hart register file (dcsr=0x7b0, dpc=0x7b1, misa=0x301, GPRs 0x1000..0x101f)
  reg [31:0] gpr [0:31];
  reg [31:0] dcsr = 32'h4000_0003;
  reg [31:0] dpc  = 32'h8000_0000;
  reg [31:0] ram [0:1023]; // 4 KiB RAM at 0x0000_0000..0x0000_0FFF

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
    .core_regs_resp_v(regs_resp_v),
    .core_regs_resp_x(regs_resp),
    .core_mem_valid  (core_mem_valid),
    .core_mem_req    (core_mem_req),
    .core_mem_ready_r(1'b1),
    .core_mem_resp_v (mem_resp_v),
    .core_mem_resp_x (mem_resp),
    .core_haltreq    (core_haltreq),
    .core_resumereq  (core_resumereq),
    .core_ndmreset   (core_ndmreset),
    .core_status_halted(core_halted)
  );

  integer idx;
  always_ff @(posedge clk) begin
    if (!rst_n || core_ndmreset) begin
      core_halted <= 1'b0;
      regs_resp_v <= 1'b0;
      mem_resp_v  <= 1'b0;
      dcsr        <= 32'h4000_0003;
      dpc         <= 32'h8000_0000;
      for (idx = 0; idx < 32; idx = idx + 1) gpr[idx] <= 32'd0;
    end else begin
      if (core_haltreq) core_halted <= 1'b1;
      else if (core_resumereq) core_halted <= 1'b0;

      regs_resp_v <= core_regs_valid;
      if (core_regs_valid) begin
        logic [15:0] raddr;
        logic        rwr;
        logic [31:0] rwdata;
        raddr  = core_regs_req[52:37];
        rwr    = core_regs_req[36];
        rwdata = core_regs_req[35:4];
        if (raddr == 16'h07B0) begin
          if (rwr) dcsr <= rwdata;
          regs_resp <= {dcsr, 1'b0};
        end else if (raddr == 16'h07B1) begin
          if (rwr) dpc <= rwdata;
          regs_resp <= {dpc, 1'b0};
        end else if (raddr == 16'h0301) begin
          regs_resp <= {32'h4000_1100, 1'b0}; // RV32IM
        end else if (raddr >= 16'h1000 && raddr < 16'h1020) begin
          if (rwr && raddr[4:0] != 5'd0) gpr[raddr[4:0]] <= rwdata;
          regs_resp <= {(raddr[4:0] == 5'd0) ? 32'd0 : gpr[raddr[4:0]], 1'b0};
        end else begin
          regs_resp <= {32'd0, 1'b1};
        end
      end

      mem_resp_v <= core_mem_valid;
      if (core_mem_valid) begin
        logic [31:0] maddr;
        logic        mwr;
        logic [31:0] mwdata;
        logic [3:0]  mstrb;
        maddr  = core_mem_req[68:37];
        mwr    = core_mem_req[36];
        mwdata = core_mem_req[35:4];
        mstrb  = core_mem_req[3:0];
        if (maddr < 32'h0000_1000) begin
          if (mwr) begin
            if (mstrb[0]) ram[maddr[11:2]][7:0]   <= mwdata[7:0];
            if (mstrb[1]) ram[maddr[11:2]][15:8]  <= mwdata[15:8];
            if (mstrb[2]) ram[maddr[11:2]][23:16] <= mwdata[23:16];
            if (mstrb[3]) ram[maddr[11:2]][31:24] <= mwdata[31:24];
          end
          mem_resp <= {ram[maddr[11:2]], 1'b0};
        end else begin
          mem_resp <= {32'd0, 1'b1};
        end
      end
    end
  end
endmodule
