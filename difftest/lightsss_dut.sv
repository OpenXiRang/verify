`timescale 1ns/1ps
module lightsss_dut (
  input  logic        clk,
  input  logic        rst_n,
  output logic [31:0] cycle_o,
  output logic [31:0] acc_o
);
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      cycle_o <= 32'd0;
      acc_o   <= 32'h1;
    end else begin
      cycle_o <= cycle_o + 32'd1;
      acc_o   <= {acc_o[30:0], acc_o[31] ^ acc_o[21] ^ acc_o[1] ^ acc_o[0]} ^ cycle_o;
    end
  end
endmodule
