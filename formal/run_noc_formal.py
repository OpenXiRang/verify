#!/usr/bin/env python3
"""Run SymbiYosys unbounded formal prove & real DUT RTL mutation-kill checks on the OpenXiRang unified NoC framework."""
import argparse
import pathlib
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from run_sim_ip_formal import resolve_tool_env

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "formal_noc"


ARB_BSV = """package FormalNocArb;

import Vector::*;
import NocTypes::*;
import NocArb::*;

interface FormalNocArbIfc;
  (* always_ready, always_enabled, prefix = "" *)
  method Action step(
    (* port = "req" *)    Bit#(5)  req,
    (* port = "qos0" *)   UInt#(2) qos0,
    (* port = "qos1" *)   UInt#(2) qos1,
    (* port = "qos2" *)   UInt#(2) qos2,
    (* port = "qos3" *)   UInt#(2) qos3,
    (* port = "qos4" *)   UInt#(2) qos4,
    (* port = "turn" *)   UInt#(3) turn,
    (* port = "do_upd" *) Bool     doUpd
  );
  (* always_ready, result = "qos_gnt" *)  method Bit#(5)  qosGnt;
  (* always_ready, result = "mat_gnt" *)  method Bit#(5)  matGnt;
  (* always_ready, result = "mat_flat" *) method Bit#(25) matFlat;
endinterface

(* synthesize *)
module mkFormalNocArb(FormalNocArbIfc);
  Reg#(Vector#(5, Bit#(5))) matR <- mkReg(initMatrix);

  Wire#(Bit#(5))  reqW   <- mkDWire(0);
  Wire#(UInt#(2)) qos0W  <- mkDWire(0);
  Wire#(UInt#(2)) qos1W  <- mkDWire(0);
  Wire#(UInt#(2)) qos2W  <- mkDWire(0);
  Wire#(UInt#(2)) qos3W  <- mkDWire(0);
  Wire#(UInt#(2)) qos4W  <- mkDWire(0);
  Wire#(UInt#(3)) turnW  <- mkDWire(0);
  Wire#(Bool)     doUpdW <- mkDWire(False);

  function Vector#(5, Bool) reqVec();
    Vector#(5, Bool) v = newVector;
    for (Integer i = 0; i < 5; i = i + 1) v[i] = (reqW[i] == 1);
    return v;
  endfunction

  function Vector#(5, UInt#(2)) qosVec();
    Vector#(5, UInt#(2)) q = newVector;
    q[0] = qos0W; q[1] = qos1W; q[2] = qos2W; q[3] = qos3W; q[4] = qos4W;
    return q;
  endfunction

  function Bit#(5) maskFromPick(Maybe#(UInt#(3)) p);
    Bit#(5) g = 0;
    if (p matches tagged Valid .w) g[w] = 1'b1;
    return g;
  endfunction

  rule upd_mat (doUpdW);
    if (matrixPick(reqVec(), matR) matches tagged Valid .w)
      matR <= matrixUpdate(matR, w);
  endrule

  method Action step(Bit#(5) req, UInt#(2) qos0, UInt#(2) qos1, UInt#(2) qos2,
                     UInt#(2) qos3, UInt#(2) qos4, UInt#(3) turn, Bool doUpd);
    reqW   <= req;
    qos0W  <= qos0;
    qos1W  <= qos1;
    qos2W  <= qos2;
    qos3W  <= qos3;
    qos4W  <= qos4;
    turnW  <= turn;
    doUpdW <= doUpd;
  endmethod

  method Bit#(5) qosGnt;
    UInt#(3) st = (turnW < 5) ? turnW : 0;
    return maskFromPick(qosPick(reqVec(), qosVec(), st));
  endmethod

  method Bit#(5) matGnt = maskFromPick(matrixPick(reqVec(), matR));

  method Bit#(25) matFlat = {matR[4], matR[3], matR[2], matR[1], matR[0]};
endmodule

endpackage
"""

ARB_SV = """module formal_noc_arb(
  input wire       clk,
  input wire [4:0] req,
  input wire [1:0] qos0,
  input wire [1:0] qos1,
  input wire [1:0] qos2,
  input wire [1:0] qos3,
  input wire [1:0] qos4,
  input wire [2:0] turn,
  input wire       do_upd
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);

  wire [4:0]  qos_gnt;
  wire [4:0]  mat_gnt;
  wire [24:0] mat_flat;

  mkFormalNocArb dut (
    .CLK(clk),
    .RST_N(rst_n),
    .req(req),
    .qos0(qos0),
    .qos1(qos1),
    .qos2(qos2),
    .qos3(qos3),
    .qos4(qos4),
    .turn(turn),
    .do_upd(do_upd),
    .qos_gnt(qos_gnt),
    .mat_gnt(mat_gnt),
    .mat_flat(mat_flat)
  );

  wire [1:0] q_arr [0:4];
  assign q_arr[0] = qos0;
  assign q_arr[1] = qos1;
  assign q_arr[2] = qos2;
  assign q_arr[3] = qos3;
  assign q_arr[4] = qos4;

  reg       f_prev_upd = 1'b0;
  reg [2:0] f_prev_win = 3'd0;

  always @(*) begin
    assume (turn < 3'd5);
    if (!rst_n) assume (!do_upd);
  end

  integer i, j, k;
  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt  <= f_rst_cnt + 2'd1;
      f_prev_upd <= 1'b0;
      f_prev_win <= 3'd0;
    end else begin
      assert ($onehot0(qos_gnt));
      assert ($onehot0(mat_gnt));
      assert ((qos_gnt & ~req) == 5'd0);
      assert ((mat_gnt & ~req) == 5'd0);
      if (req != 5'd0) begin
        assert (qos_gnt != 5'd0);
        assert (mat_gnt != 5'd0);
      end

      for (k = 0; k < 5; k = k + 1) begin
        for (j = 0; j < 5; j = j + 1) begin
          if (qos_gnt[k] && req[j])
            assert (q_arr[k] >= q_arr[j]);
        end
      end

      for (i = 0; i < 5; i = i + 1) begin
        assert (mat_flat[i * 5 + i] == 1'b0);
        for (j = i + 1; j < 5; j = j + 1)
          assert (mat_flat[i * 5 + j] == ~mat_flat[j * 5 + i]);
      end

      if (f_prev_upd) begin
        assert (mat_flat[f_prev_win * 5 +: 5] == 5'b00000);
        for (i = 0; i < 5; i = i + 1)
          if (i[2:0] != f_prev_win)
            assert (mat_flat[i * 5 + f_prev_win] == 1'b1);
      end

      f_prev_upd <= do_upd && (mat_gnt != 5'd0);
      for (i = 0; i < 5; i = i + 1)
        if (mat_gnt[i]) f_prev_win <= i[2:0];
    end
  end
endmodule
"""


ROUTE_BSV = """package FormalNocRoute;

import Noc::*;
import NocTypes::*;
import NocTopo::*;

interface FormalNocRouteIfc;
  (* always_ready, always_enabled, prefix = "" *)
  method Action query(
    (* port = "here" *)   UInt#(2) here,
    (* port = "dest" *)   UInt#(2) dest,
    (* port = "in_dir" *) UInt#(3) inDirRaw,
    (* port = "in_vc" *)  Bit#(1)  inVc
  );
  (* always_ready, result = "mesh_dir" *)       method Bit#(3)  meshDir;
  (* always_ready, result = "mesh_next" *)      method UInt#(2) meshNext;
  (* always_ready, result = "mesh_turn_ok" *)   method Bool     meshTurnOk;
  (* always_ready, result = "torus_dir" *)      method Bit#(3)  torusDir;
  (* always_ready, result = "torus_vc" *)       method Bit#(1)  torusVc;
  (* always_ready, result = "ring_dir" *)       method Bit#(3)  ringDir;
  (* always_ready, result = "ring_next" *)      method UInt#(2) ringNext;
  (* always_ready, result = "ring_vc" *)        method Bit#(1)  ringVc;
endinterface

(* synthesize *)
module mkFormalNocRoute(FormalNocRouteIfc);
  Wire#(UInt#(2)) hereW  <- mkDWire(0);
  Wire#(UInt#(2)) destW  <- mkDWire(0);
  Wire#(UInt#(3)) inDirW <- mkDWire(0);
  Wire#(Bit#(1))  inVcW  <- mkDWire(0);

  Mesh#(2, 2)  meshT  = Mesh;
  Torus#(2, 2) torusT = Torus;
  BiRing#(4)   ringT  = BiRing;

  function Tuple3#(Bit#(3), UInt#(2), Bool) evalMesh();
    Bit#(3) dOut = 0;
    UInt#(2) nxt = hereW;
    Bool turnOk  = True;
    for (Integer h = 0; h < 4; h = h + 1)
      for (Integer d = 0; d < 4; d = d + 1)
        if (hereW == fromInteger(h) && destW == fromInteger(d)) begin
          Dir d0 = step(meshT, h, d);
          dOut = pack(dirOf(d0));
          case (neighbour(meshT, h, d0)) matches
            tagged Valid .nh: begin
              nxt = fromInteger(nh);
              Dir d1 = step(meshT, nh, d);
              if (d1 != Local) turnOk = turnAllowedXY(d0, d1);
            end
            tagged Invalid: nxt = fromInteger(h);
          endcase
        end
    return tuple3(dOut, nxt, turnOk);
  endfunction

  function Tuple2#(Bit#(3), Bit#(1)) evalTorus();
    Bit#(3) dOut = 0;
    Bit#(1) vOut = 0;
    for (Integer h = 0; h < 4; h = h + 1)
      for (Integer d = 0; d < 4; d = d + 1)
        for (Integer ip = 0; ip < 5; ip = ip + 1)
          for (Integer iv = 0; iv < 2; iv = iv + 1)
            if (hereW == fromInteger(h) && destW == fromInteger(d)
                && inDirW == fromInteger(ip) && inVcW == fromInteger(iv)) begin
              Dir inD = unpack(fromInteger(ip));
              let res = vcStep(torusT, h, d, inD, fromInteger(iv));
              dOut = pack(dirOf(tpl_1(res)));
              vOut = pack(tpl_2(res))[0];
            end
    return tuple2(dOut, vOut);
  endfunction

  function Tuple3#(Bit#(3), UInt#(2), Bit#(1)) evalRing();
    Bit#(3)  dOut = 0;
    UInt#(2) nxt  = hereW;
    Bit#(1)  vOut = 0;
    for (Integer h = 0; h < 4; h = h + 1)
      for (Integer d = 0; d < 4; d = d + 1)
        for (Integer iv = 0; iv < 2; iv = iv + 1)
          if (hereW == fromInteger(h) && destW == fromInteger(d) && inVcW == fromInteger(iv)) begin
            let res = vcStep(ringT, h, d, Local, fromInteger(iv));
            Dir dir = tpl_1(res);
            dOut = pack(dirOf(dir));
            vOut = pack(tpl_2(res))[0];
            case (neighbour(ringT, h, dir)) matches
              tagged Valid .nh: nxt = fromInteger(nh);
              tagged Invalid:   nxt = fromInteger(h);
            endcase
          end
    return tuple3(dOut, nxt, vOut);
  endfunction

  method Action query(UInt#(2) here, UInt#(2) dest, UInt#(3) inDirRaw, Bit#(1) inVc);
    hereW  <= here;
    destW  <= dest;
    inDirW <= (inDirRaw < 5) ? inDirRaw : 0;
    inVcW  <= inVc;
  endmethod

  method Bit#(3)  meshDir    = tpl_1(evalMesh());
  method UInt#(2) meshNext   = tpl_2(evalMesh());
  method Bool     meshTurnOk = tpl_3(evalMesh());
  method Bit#(3)  torusDir   = tpl_1(evalTorus());
  method Bit#(1)  torusVc    = tpl_2(evalTorus());
  method Bit#(3)  ringDir    = tpl_1(evalRing());
  method UInt#(2) ringNext   = tpl_2(evalRing());
  method Bit#(1)  ringVc     = tpl_3(evalRing());
endmodule

endpackage
"""

ROUTE_SV = """module formal_noc_route(
  input wire       clk,
  input wire [1:0] here,
  input wire [1:0] dest,
  input wire [2:0] in_dir,
  input wire       in_vc
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);

  wire [2:0] mesh_dir, torus_dir, ring_dir;
  wire [1:0] mesh_next, ring_next;
  wire       mesh_turn_ok, torus_vc, ring_vc;

  mkFormalNocRoute dut (
    .CLK(clk),
    .RST_N(rst_n),
    .here(here),
    .dest(dest),
    .in_dir(in_dir),
    .in_vc(in_vc),
    .mesh_dir(mesh_dir),
    .mesh_next(mesh_next),
    .mesh_turn_ok(mesh_turn_ok),
    .torus_dir(torus_dir),
    .torus_vc(torus_vc),
    .ring_dir(ring_dir),
    .ring_next(ring_next),
    .ring_vc(ring_vc)
  );

  function [1:0] mdist;
    input [1:0] a;
    input [1:0] b;
    begin
      mdist = (a[0] ^ b[0]) + (a[1] ^ b[1]);
    end
  endfunction

  function [1:0] rdist;
    input [1:0] a;
    input [1:0] b;
    reg [1:0] cw, ccw;
    begin
      cw  = b - a;
      ccw = a - b;
      rdist = (cw <= ccw) ? cw : ccw;
    end
  endfunction

  always @(*) assume (in_dir < 3'd5);

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt <= f_rst_cnt + 2'd1;
    end else begin
      if (here == dest) begin
        assert (mesh_dir  == 3'd0);
        assert (torus_dir == 3'd0);
        assert (ring_dir  == 3'd0);
        assert (torus_vc  == in_vc);
        assert (ring_vc   == in_vc);
      end else begin
        assert (mesh_dir  != 3'd0);
        assert (torus_dir != 3'd0);
        assert (ring_dir  != 3'd0);
        assert (mesh_turn_ok == 1'b1);
        assert (mdist(mesh_next, dest) == mdist(here, dest) - 2'd1);
        assert (rdist(ring_next, dest) == rdist(here, dest) - 2'd1);
        assert (ring_vc >= in_vc);
        // Torus monotonic VC within X dimension (here[0] != dest[0]) and within Y dimension.
        if (here[0] != dest[0])
          assert (torus_vc >= in_vc);
        else if (in_dir == 3'd1 || in_dir == 3'd3)
          assert (torus_vc >= in_vc);
      end
    end
  end
endmodule
"""


ROUTER_BSV = """package FormalNocRouter;

import Vector::*;
import Noc::*;
import NocTypes::*;
import NocTopo::*;
import NocRouter::*;

interface FormalNocRouterIfc;
  (* always_ready, always_enabled, prefix = "" *)
  method Action drive(
    (* port = "in0_v" *)    Bool     in0V,
    (* port = "in0_kind" *) FlitKind in0Kind,
    (* port = "in0_pay" *)  Bit#(32) in0Pay,
    (* port = "in2_v" *)    Bool     in2V,
    (* port = "in2_kind" *) FlitKind in2Kind,
    (* port = "in2_pay" *)  Bit#(32) in2Pay,
    (* port = "cred2_v" *)  Bool     cred2V,
    (* port = "cred2_vc" *) UInt#(4) cred2Vc,
    (* port = "cred3_v" *)  Bool     cred3V,
    (* port = "cred3_vc" *) UInt#(4) cred3Vc
  );
  (* always_ready, result = "in0_cred_v" *)  method Bool     in0CredV;
  (* always_ready, result = "in0_cred_vc" *) method UInt#(4) in0CredVc;
  (* always_ready, result = "in2_cred_v" *)  method Bool     in2CredV;
  (* always_ready, result = "in2_cred_vc" *) method UInt#(4) in2CredVc;
  (* always_ready, result = "out2_v" *)      method Bool     out2V;
  (* always_ready, result = "out2_vc" *)     method UInt#(4) out2Vc;
  (* always_ready, result = "out3_v" *)      method Bool     out3V;
  (* always_ready, result = "out3_kind" *)   method FlitKind out3Kind;
  (* always_ready, result = "out3_vc" *)     method UInt#(4) out3Vc;
  (* always_ready, result = "out3_pay" *)    method Bit#(32) out3Pay;
endinterface

(* synthesize *)
module mkFormalNocRouter(FormalNocRouterIfc);
  Mesh#(2, 2) topo = Mesh;
  VcRouter#(2, 32) dut <- mkVcRouter(topo, 0, ArbRR, 2);

  mkTieOffFlitRx(dut.inp[1]);
  mkTieOffFlitRx(dut.inp[3]);
  mkTieOffFlitRx(dut.inp[4]);
  mkTieOffFlitTx(dut.outp[0]);
  mkTieOffFlitTx(dut.outp[1]);
  mkTieOffFlitTx(dut.outp[4]);

  method Action drive(Bool in0V, FlitKind in0Kind, Bit#(32) in0Pay,
                      Bool in2V, FlitKind in2Kind, Bit#(32) in2Pay,
                      Bool cred2V, UInt#(4) cred2Vc,
                      Bool cred3V, UInt#(4) cred3Vc);
    dut.inp[0].send(in0V, Flit { kind: in0Kind, vc: 0, vnet: 0, qos: 1, payload: in0Pay });
    dut.inp[2].send(in2V, Flit { kind: in2Kind, vc: 0, vnet: 0, qos: 1, payload: in2Pay });
    dut.outp[2].credit(cred2V, cred2Vc);
    dut.outp[3].credit(cred3V, cred3Vc);
  endmethod

  method Bool     in0CredV  = dut.inp[0].creditValid;
  method UInt#(4) in0CredVc = dut.inp[0].creditVc;
  method Bool     in2CredV  = dut.inp[2].creditValid;
  method UInt#(4) in2CredVc = dut.inp[2].creditVc;
  method Bool     out2V     = dut.outp[2].valid;
  method UInt#(4) out2Vc    = dut.outp[2].flit.vc;
  method Bool     out3V     = dut.outp[3].valid;
  method FlitKind out3Kind  = dut.outp[3].flit.kind;
  method UInt#(4) out3Vc    = dut.outp[3].flit.vc;
  method Bit#(32) out3Pay   = dut.outp[3].flit.payload;
endmodule

endpackage
"""

CREDIT_SV = """module formal_noc_credit(
  input wire        clk,
  input wire        in0_v,
  input wire [1:0]  in0_kind,
  input wire [31:0] in0_pay,
  input wire        cred2_v
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);

  wire       in0_cred_v, in2_cred_v, out2_v, out3_v;
  wire [3:0] in0_cred_vc, in2_cred_vc, out2_vc, out3_vc;
  wire [1:0] out3_kind;
  wire [31:0] out3_pay;

  mkFormalNocRouter dut (
    .CLK(clk),
    .RST_N(rst_n),
    .in0_v(in0_v),
    .in0_kind(in0_kind),
    .in0_pay(in0_pay),
    .in2_v(1'b0),
    .in2_kind(2'd3),
    .in2_pay(32'd0),
    .cred2_v(cred2_v),
    .cred2_vc(4'd0),
    .cred3_v(1'b0),
    .cred3_vc(4'd0),
    .in0_cred_v(in0_cred_v),
    .in0_cred_vc(in0_cred_vc),
    .in2_cred_v(in2_cred_v),
    .in2_cred_vc(in2_cred_vc),
    .out2_v(out2_v),
    .out2_vc(out2_vc),
    .out3_v(out3_v),
    .out3_kind(out3_kind),
    .out3_vc(out3_vc),
    .out3_pay(out3_pay)
  );

  // Upstream & downstream VC0 credit counters (bufDepth = 2).
  reg [2:0] f_in0_cred     = 3'd2;
  reg [2:0] f_out2_cred    = 3'd2;
  reg [2:0] f_out2_used    = 3'd0;

  always @(*) begin
    if (!rst_n) begin
      assume (!in0_v);
      assume (!cred2_v);
    end else begin
      assume (in0_kind == 2'd3); // FlitSingle packets targeting node 1 -> East (port 2)
      assume (in0_pay[31:24] == 8'd1);
      if (f_in0_cred == 3'd0) assume (!in0_v);
      if (f_out2_used == 3'd0) assume (!cred2_v);
    end
  end

  wire in0_ret  = in0_cred_v && (in0_cred_vc == 4'd0);
  wire out2_tx0 = out2_v && (out2_vc == 4'd0);

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt   <= f_rst_cnt + 2'd1;
      f_in0_cred  <= 3'd2;
      f_out2_cred <= 3'd2;
      f_out2_used <= 3'd0;
    end else begin
      // Assert router never fires tx on empty credit and credit balance stays bounded.
      assert (!(out2_tx0 && (f_out2_cred == 3'd0)));
      assert (f_out2_cred <= 3'd2);
      assert (f_in0_cred  <= 3'd2);
      assert ((f_out2_cred + f_out2_used) == 3'd2);

      f_in0_cred  <= f_in0_cred  - (in0_v    ? 3'd1 : 3'd0) + (in0_ret  ? 3'd1 : 3'd0);
      f_out2_cred <= f_out2_cred - (out2_tx0 ? 3'd1 : 3'd0) + (cred2_v  ? 3'd1 : 3'd0);
      f_out2_used <= f_out2_used + (out2_tx0 ? 3'd1 : 3'd0) - (cred2_v  ? 3'd1 : 3'd0);
    end
  end
endmodule
"""

WORMHOLE_SV = """module formal_noc_wormhole(
  input wire        clk,
  input wire        in0_v,
  input wire [1:0]  in0_kind,
  input wire [31:0] in0_pay,
  input wire        in2_v,
  input wire [1:0]  in2_kind,
  input wire [31:0] in2_pay,
  input wire        cred3_v
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);

  wire       in0_cred_v, in2_cred_v, out2_v, out3_v;
  wire [3:0] in0_cred_vc, in2_cred_vc, out2_vc, out3_vc;
  wire [1:0] out3_kind;
  wire [31:0] out3_pay;

  mkFormalNocRouter dut (
    .CLK(clk),
    .RST_N(rst_n),
    .in0_v(in0_v),
    .in0_kind(in0_kind),
    .in0_pay(in0_pay),
    .in2_v(in2_v),
    .in2_kind(in2_kind),
    .in2_pay(in2_pay),
    .cred2_v(1'b0),
    .cred2_vc(4'd0),
    .cred3_v(cred3_v),
    .cred3_vc(4'd0),
    .in0_cred_v(in0_cred_v),
    .in0_cred_vc(in0_cred_vc),
    .in2_cred_v(in2_cred_v),
    .in2_cred_vc(in2_cred_vc),
    .out2_v(out2_v),
    .out2_vc(out2_vc),
    .out3_v(out3_v),
    .out3_kind(out3_kind),
    .out3_vc(out3_vc),
    .out3_pay(out3_pay)
  );

  // FlitKind encoding: 0=FlitHead, 1=FlitBody, 2=FlitTail, 3=FlitSingle
  reg [2:0] f_in0_cred  = 3'd2;
  reg [2:0] f_in2_cred  = 3'd2;
  reg [2:0] f_out3_used = 3'd0;
  reg       f_in0_open  = 1'b0;
  reg       f_in2_open  = 1'b0;
  reg       f_out3_lock = 1'b0;
  reg       f_out3_tag  = 1'b0;

  always @(*) begin
    if (!rst_n) begin
      assume (!in0_v && !in2_v && !cred3_v);
    end else begin
      if (f_in0_cred == 3'd0) assume (!in0_v);
      if (f_in2_cred == 3'd0) assume (!in2_v);
      if (f_out3_used == 3'd0) assume (!cred3_v);
      // Tag bit payload[0]: 0 from inp[0], 1 from inp[2]; destination node 2 -> South (port 3).
      assume (in0_pay[0] == 1'b0);
      assume (in2_pay[0] == 1'b1);
      if (!f_in0_open)
        assume (in0_kind == 2'd0 || in0_kind == 2'd3);
      else
        assume (in0_kind == 2'd1 || in0_kind == 2'd2);
      if (!f_in2_open)
        assume (in2_kind == 2'd0 || in2_kind == 2'd3);
      else
        assume (in2_kind == 2'd1 || in2_kind == 2'd2);
      if (in0_kind == 2'd0 || in0_kind == 2'd3) assume (in0_pay[31:24] == 8'd2);
      if (in2_kind == 2'd0 || in2_kind == 2'd3) assume (in2_pay[31:24] == 8'd2);
    end
  end

  wire in0_ret = in0_cred_v && (in0_cred_vc == 4'd0);
  wire in2_ret = in2_cred_v && (in2_cred_vc == 4'd0);
  wire out3_tx0 = out3_v && (out3_vc == 4'd0);

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt   <= f_rst_cnt + 2'd1;
      f_in0_cred  <= 3'd2;
      f_in2_cred  <= 3'd2;
      f_out3_used <= 3'd0;
      f_in0_open  <= 1'b0;
      f_in2_open  <= 1'b0;
      f_out3_lock <= 1'b0;
      f_out3_tag  <= 1'b0;
    end else begin
      f_in0_cred  <= f_in0_cred  - (in0_v ? 3'd1 : 3'd0) + (in0_ret ? 3'd1 : 3'd0);
      f_in2_cred  <= f_in2_cred  - (in2_v ? 3'd1 : 3'd0) + (in2_ret ? 3'd1 : 3'd0);
      f_out3_used <= f_out3_used + (out3_tx0 ? 3'd1 : 3'd0) - (cred3_v ? 3'd1 : 3'd0);

      if (in0_v) begin
        if (in0_kind == 2'd0) f_in0_open <= 1'b1;
        else if (in0_kind == 2'd2) f_in0_open <= 1'b0;
      end
      if (in2_v) begin
        if (in2_kind == 2'd0) f_in2_open <= 1'b1;
        else if (in2_kind == 2'd2) f_in2_open <= 1'b0;
      end

      // Assert zero wormhole packet interleaving on shared South output vc0.
      if (out3_v) begin
        assert (out3_vc == 4'd0);
        if (out3_kind == 2'd0) begin
          assert (!f_out3_lock);
          f_out3_lock <= 1'b1;
          f_out3_tag  <= out3_pay[0];
        end else if (out3_kind == 2'd3) begin
          assert (!f_out3_lock);
        end else if (out3_kind == 2'd1) begin
          assert (f_out3_lock);
          assert (out3_pay[0] == f_out3_tag);
        end else if (out3_kind == 2'd2) begin
          assert (f_out3_lock);
          assert (out3_pay[0] == f_out3_tag);
          f_out3_lock <= 1'b0;
        end
      end
    end
  end
endmodule
"""


def find_bsc_lib(env: dict[str, str]) -> pathlib.Path:
    bsc_bin = shutil.which("bsc", path=env["PATH"])
    assert bsc_bin, "bsc not found"
    return pathlib.Path(bsc_bin).resolve().parent.parent / "lib" / "Verilog"


def run_target(
    name: str,
    bsv_name: str,
    bsv_src: str,
    bsv_mod: str,
    sv_src: str,
    engine_mode: str,
    mut_pattern: str,
    mut_replacement: str,
    env: dict[str, str],
    xr_repos: pathlib.Path,
    bsc_lib: pathlib.Path,
    solver: str,
    depth: int,
) -> None:
    ip_dir = BUILD / name
    if ip_dir.exists():
        shutil.rmtree(ip_dir)
    rtl_dir = ip_dir / "rtl"
    b_dir = ip_dir / ".bsc"
    rtl_dir.mkdir(parents=True)
    b_dir.mkdir(parents=True)

    bsv_path = ip_dir / bsv_name
    bsv_path.write_text(bsv_src, encoding="utf-8", newline="\n")

    bsc_path = ":".join([
        str(xr_repos / "noc" / "hwsrc"),
        str(xr_repos / "xrabi" / "hwsrc"),
        str(xr_repos / "xrmath" / "hwsrc"),
        str(xr_repos / "xrchan" / "hwsrc"),
        "+",
    ])
    subprocess.run(
        [
            "bsc", "+RTS", "-K512m", "-RTS",
            "-verilog", "-u", "-vdir", str(rtl_dir), "-bdir", str(b_dir),
            "-info-dir", str(b_dir), "-p", bsc_path, "-g", bsv_mod, str(bsv_path),
        ],
        env=env, check=True, stdout=subprocess.DEVNULL,
    )

    # Copy any BSC Verilog primitive instantiated by generated RTL (e.g., FIFO2, SizedFIFO).
    inst_re = re.compile(r"^\s+([A-Z][A-Za-z0-9_]*)\s+#?\(", re.MULTILINE)
    needed: set[str] = set()
    for vf in rtl_dir.glob("*.v"):
        for mod in inst_re.findall(vf.read_text(encoding="utf-8")):
            if not (rtl_dir / f"{mod}.v").exists() and (bsc_lib / f"{mod}.v").exists():
                needed.add(mod)
    for mod in sorted(needed):
        shutil.copy2(bsc_lib / f"{mod}.v", rtl_dir / f"{mod}.v")

    gen_files = sorted(p.name for p in rtl_dir.glob("*.v") if p.stem not in needed)
    prim_files = sorted(f"{m}.v" for m in needed)
    assert gen_files, f"No Verilog emitted for {name}"

    sv_name = f"formal_{name}.sv"
    (ip_dir / sv_name).write_text(sv_src, encoding="utf-8", newline="\n")

    read_cmds = []
    for pf in prim_files:
        read_cmds.append(f"read -formal {pf}")
    for gf in gen_files:
        read_cmds.append(f"read -formal -DBSV_NO_INITIAL_BLOCKS {gf}")
    read_cmds.append(f"read -formal {sv_name}")

    all_rtl = prim_files + gen_files
    file_list = "\n".join(str(rtl_dir / f) for f in all_rtl) + f"\n{ip_dir / sv_name}"

    if engine_mode == "pdr":
        opt_blk = "[options]\nmode prove\n"
        eng_blk = "[engines]\nabc pdr\n"
        eng_desc = "abc pdr"
    else:
        opt_blk = f"[options]\nmode prove\ndepth {depth}\n"
        eng_blk = f"[engines]\nsmtbmc {solver}\n"
        eng_desc = f"smtbmc {solver}"

    sby_txt = (
        f"{opt_blk}\n"
        f"{eng_blk}\n"
        f"[script]\n" + "\n".join(read_cmds) + f"\nprep -top formal_{name}\n\n"
        f"[files]\n{file_list}\n"
    )
    sby_path = ip_dir / f"{name}.sby"
    sby_path.write_text(sby_txt, encoding="utf-8", newline="\n")

    res = subprocess.run(["sby", "-f", sby_path.name], cwd=ip_dir, env=env, capture_output=True, text=True, timeout=240)
    if res.returncode != 0 or "DONE (PASS" not in res.stdout:
        raise RuntimeError(f"Formal prove failed for {name}:\n{res.stdout}\n{res.stderr}")

    # Real compiled DUT Verilog mutation kill
    dut_v = rtl_dir / f"{bsv_mod}.v"
    orig_v = dut_v.read_text(encoding="utf-8")
    mut_v, nsubs = re.subn(mut_pattern, mut_replacement, orig_v, count=1, flags=re.S)
    assert nsubs == 1 and mut_v != orig_v, f"DUT RTL mutation pattern not matched in {dut_v}"
    dut_v.write_text(mut_v, encoding="utf-8", newline="\n")

    mres = subprocess.run(["sby", "-f", sby_path.name], cwd=ip_dir, env=env, capture_output=True, text=True, timeout=180)
    dut_v.write_text(orig_v, encoding="utf-8", newline="\n")
    killed = mres.returncode != 0 and ("DONE (FAIL" in mres.stdout or "Status: FAILED" in mres.stdout)
    if not killed:
        raise RuntimeError(f"MUTATION SURVIVED for {name} (rc={mres.returncode}):\n{mres.stdout[-1200:]}")
    print(f"[FORMAL_NOC] {name}: PASS (mode prove, {eng_desc}) + MUTANT KILLED", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="Run a single formal target by name")
    args = ap.parse_args()

    env, xr_repos, _ = resolve_tool_env()
    bsc_lib = find_bsc_lib(env)
    solver = "bitwuzla" if shutil.which("bitwuzla", path=env["PATH"]) else "z3"

    specs = (
        (
            "noc_arb", "FormalNocArb.bsv", ARB_BSV, "mkFormalNocArb", ARB_SV,
            "smt", r"assign\s+qos_gnt\s*=\s*.*?;", "assign qos_gnt = 5'b11111 ;", 20,
        ),
        (
            "noc_route", "FormalNocRoute.bsv", ROUTE_BSV, "mkFormalNocRoute", ROUTE_SV,
            "pdr", r"assign\s+mesh_turn_ok\s*=\s*.*?;", "assign mesh_turn_ok = 1'd0 ;", 12,
        ),
        (
            "noc_credit", "FormalNocRouter.bsv", ROUTER_BSV, "mkFormalNocRouter", CREDIT_SV,
            "pdr", r"assign\s+out2_v\s*=\s*.*?;", "assign out2_v = 1'b1 ;", 20,
        ),
        (
            "noc_wormhole", "FormalNocRouter.bsv", ROUTER_BSV, "mkFormalNocRouter", WORMHOLE_SV,
            "pdr", r"assign\s+out3_vc\s*=\s*.*?;", "assign out3_vc = 4'd1 ;", 20,
        ),
    )
    selected = tuple(s for s in specs if not args.only or s[0] == args.only)
    if not selected:
        raise SystemExit(f"Unknown target: {args.only}")

    for name, bsv_name, bsv_src, bsv_mod, sv_src, eng_mode, mpat, mrep, depth in selected:
        run_target(
            name, bsv_name, bsv_src, bsv_mod, sv_src, eng_mode, mpat, mrep,
            env, xr_repos, bsc_lib, solver, depth,
        )
    n = len(selected)
    print(f"ALL_NOC_FORMAL_PASS ({n}/{n} prove, {n}/{n} mutants killed)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
