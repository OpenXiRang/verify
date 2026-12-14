package RvdbgTop;
import Rvdbg::*;
(* synthesize *)
(* default_clock_osc = "clk", default_reset = "rst_n" *)
module mkRvdbgJtagTop(RvdbgCore);
  RvdbgCore m <- mkRvdbgOf(32'h1DEAD001);
  return m;
endmodule
endpackage
