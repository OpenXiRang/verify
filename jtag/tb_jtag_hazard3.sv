`timescale 1ns/1ps
module tb_jtag_hazard3 (
  input  logic clk,
  input  logic rst_n,
  input  logic jtag_tck,
  input  logic jtag_tms,
  input  logic jtag_tdi,
  output logic jtag_tdo
);
  wire        dmi_psel, dmi_penable, dmi_pwrite;
  wire [8:0]  dmi_paddr;
  wire [31:0] dmi_pwdata, dmi_prdata;
  wire        dmi_pready, dmi_pslverr;
  wire        dmihardreset_req;

  wire        sys_reset_req, hart_reset_req;
  wire        hart_req_halt, hart_req_halt_on_reset, hart_req_resume;
  wire        hart_halted, hart_running;
  wire [31:0] hart_data0_rdata, hart_data0_wdata;
  wire        hart_data0_wen;
  wire [31:0] hart_instr_data;
  wire        hart_instr_data_vld, hart_instr_data_rdy;
  wire        hart_instr_caught_exception, hart_instr_caught_ebreak;
  wire [31:0] sbus_addr, sbus_wdata, sbus_rdata;
  wire        sbus_write, sbus_vld, sbus_rdy, sbus_err;
  wire [1:0]  sbus_size;

  hazard3_jtag_dtm #(
    .IDCODE(32'h0000_0001),
    .DTMCS_IDLE_HINT(3'd4),
    .W_PADDR(9)
  ) u_dtm (
    .tck             (jtag_tck),
    .trst_n          (rst_n),
    .tms             (jtag_tms),
    .tdi             (jtag_tdi),
    .tdo             (jtag_tdo),
    .dmihardreset_req(dmihardreset_req),
    .clk_dmi         (clk),
    .rst_n_dmi       (rst_n),
    .dmi_psel        (dmi_psel),
    .dmi_penable     (dmi_penable),
    .dmi_pwrite      (dmi_pwrite),
    .dmi_paddr       (dmi_paddr),
    .dmi_pwdata      (dmi_pwdata),
    .dmi_prdata      (dmi_prdata),
    .dmi_pready      (dmi_pready),
    .dmi_pslverr     (dmi_pslverr)
  );

  hazard3_dm #(
    .N_HARTS(1),
    .HAVE_SBA(0)
  ) u_dm (
    .clk                         (clk),
    .rst_n                       (rst_n && !dmihardreset_req),
    .dmi_psel                    (dmi_psel),
    .dmi_penable                 (dmi_penable),
    .dmi_pwrite                  (dmi_pwrite),
    .dmi_paddr                   (dmi_paddr),
    .dmi_pwdata                  (dmi_pwdata),
    .dmi_prdata                  (dmi_prdata),
    .dmi_pready                  (dmi_pready),
    .dmi_pslverr                 (dmi_pslverr),
    .sys_reset_req               (sys_reset_req),
    .sys_reset_done              (1'b1),
    .hart_reset_req              (hart_reset_req),
    .hart_reset_done             (1'b1),
    .hart_req_halt               (hart_req_halt),
    .hart_req_halt_on_reset      (hart_req_halt_on_reset),
    .hart_req_resume             (hart_req_resume),
    .hart_halted                 (hart_halted),
    .hart_running                (hart_running),
    .hart_data0_rdata            (hart_data0_rdata),
    .hart_data0_wdata            (hart_data0_wdata),
    .hart_data0_wen              (hart_data0_wen),
    .hart_instr_data             (hart_instr_data),
    .hart_instr_data_vld         (hart_instr_data_vld),
    .hart_instr_data_rdy         (hart_instr_data_rdy),
    .hart_instr_caught_exception (hart_instr_caught_exception),
    .hart_instr_caught_ebreak    (hart_instr_caught_ebreak),
    .sbus_addr                   (sbus_addr),
    .sbus_write                  (sbus_write),
    .sbus_size                   (sbus_size),
    .sbus_vld                    (sbus_vld),
    .sbus_rdy                    (sbus_rdy),
    .sbus_err                    (sbus_err),
    .sbus_wdata                  (sbus_wdata),
    .sbus_rdata                  (sbus_rdata)
  );

  wire        pwrup_req, clk_en, unblock_out;
  wire [31:0] haddr, hwdata;
  wire        hwrite, hmastlock, hexcl;
  wire [1:0]  htrans;
  wire [2:0]  hsize, hburst;
  wire [3:0]  hprot;
  wire [7:0]  hmaster;
  reg  [31:0] hrdata = 32'd0;

  hazard3_cpu_1port #(
    .RESET_VECTOR(32'h0000_0000),
    .MTVEC_INIT(32'h0000_0000),
    .EXTENSION_A(1),
    .EXTENSION_C(1),
    .EXTENSION_M(1),
    .CSR_M_MANDATORY(1),
    .CSR_M_TRAP(1),
    .CSR_COUNTER(1),
    .DEBUG_SUPPORT(1)
  ) u_cpu (
    .clk                        (clk),
    .clk_always_on              (clk),
    .rst_n                      (rst_n && !sys_reset_req && !hart_reset_req),
    .pwrup_req                  (pwrup_req),
    .pwrup_ack                  (pwrup_req),
    .clk_en                     (clk_en),
    .unblock_out                (unblock_out),
    .unblock_in                 (unblock_out),
    .fence_rdy                  (1'b1),
    .mhartid_val                (32'd0),
    .eco_version                (4'd0),
    .haddr                      (haddr),
    .hwrite                     (hwrite),
    .htrans                     (htrans),
    .hsize                      (hsize),
    .hburst                     (hburst),
    .hprot                      (hprot),
    .hmastlock                  (hmastlock),
    .hmaster                    (hmaster),
    .hexcl                      (hexcl),
    .hready                     (1'b1),
    .hresp                      (1'b0),
    .hexokay                    (1'b1),
    .hwdata                     (hwdata),
    .hrdata                     (hrdata),
    .dbg_req_halt               (hart_req_halt),
    .dbg_req_halt_on_reset      (hart_req_halt_on_reset),
    .dbg_req_resume             (hart_req_resume),
    .dbg_halted                 (hart_halted),
    .dbg_running                (hart_running),
    .dbg_data0_rdata            (hart_data0_rdata),
    .dbg_data0_wdata            (hart_data0_wdata),
    .dbg_data0_wen              (hart_data0_wen),
    .dbg_instr_data             (hart_instr_data),
    .dbg_instr_data_vld         (hart_instr_data_vld),
    .dbg_instr_data_rdy         (hart_instr_data_rdy),
    .dbg_instr_caught_exception (hart_instr_caught_exception),
    .dbg_instr_caught_ebreak    (hart_instr_caught_ebreak),
    .dbg_sbus_addr              (32'd0),
    .dbg_sbus_write             (1'b0),
    .dbg_sbus_size              (2'd0),
    .dbg_sbus_vld               (1'b0),
    .dbg_sbus_rdy               (sbus_rdy),
    .dbg_sbus_err               (sbus_err),
    .dbg_sbus_wdata             (32'd0),
    .dbg_sbus_rdata             (sbus_rdata),
    .irq                        (1'b0),
    .soft_irq                   (1'b0),
    .timer_irq                  (1'b0)
  );

  // 16 KiB AHB-Lite SRAM at 0x0000_0000..0x0000_3FFF with small RV32 loop:
  // 0x0: addi x10, x10, 1 (0x00150513); 0x4: j 0x0 (0xffdff06f)
  reg [31:0] sram [0:4095];
  integer i;
  initial begin
    for (i = 0; i < 4096; i = i + 1) sram[i] = 32'h0000_0013;
    sram[0] = 32'h0015_0513;
    sram[1] = 32'hffdf_f06f;
  end

  reg        dph_wr = 1'b0;
  reg [11:0] dph_idx = 12'd0;
  reg [2:0]  dph_size = 3'd0;
  reg [1:0]  dph_lsb = 2'd0;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      dph_wr   <= 1'b0;
      hrdata   <= 32'd0;
    end else begin
      if (dph_wr) begin
        if (dph_size == 3'd2) begin
          sram[dph_idx] <= hwdata;
        end else if (dph_size == 3'd1) begin
          if (dph_lsb[1]) sram[dph_idx][31:16] <= hwdata[31:16];
          else            sram[dph_idx][15:0]  <= hwdata[15:0];
        end else begin
          sram[dph_idx][dph_lsb*8 +: 8] <= hwdata[dph_lsb*8 +: 8];
        end
      end
      dph_wr   <= htrans[1] && hwrite;
      dph_idx  <= haddr[13:2];
      dph_size <= hsize;
      dph_lsb  <= haddr[1:0];
      if (htrans[1] && !hwrite)
        hrdata <= sram[haddr[13:2]];
    end
  end
endmodule
