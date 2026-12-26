#!/usr/bin/env python3
"""Wave 4 unbounded formal prove & real DUT RTL mutation-kill runner.

Targets:
  1. xrchan  AsyncFifoGray (Verilog, Gray-code CDC monotonicity)
  2. bridge  BurstSplit    (BSV, maxBeats cap + 4KB page non-crossing + beat conservation)
  3. noc     TokenBucketQos (BH/.bs, burstMax bound + allow predicate + token accounting)
  4. ipdebug DmiSplit      (BSV, multi-hart dmactive isolation + hartsel + data0/hartinfo)
"""
from __future__ import annotations

import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from run_sim_ip_formal import resolve_tool_env


BURST_SPLIT_BSV = """package FormalBurstSplit;

import BurstSplit::*;

interface FormalBurstSplitIfc;
  (* always_ready, always_enabled, prefix = "" *)
  method Action ctrl(
    (* port = "do_start" *) Bool     doStart,
    (* port = "in_addr" *)  Bit#(32) inAddr,
    (* port = "in_len" *)   Bit#(8)  inLen,
    (* port = "in_size" *)  Bit#(3)  inSize,
    (* port = "do_step" *)  Bool     doStep
  );
  (* always_ready, result = "has_chunk" *)  method Bool     hasChunk;
  (* always_ready, result = "chunk_addr" *) method Bit#(32) chunkAddr;
  (* always_ready, result = "chunk_len" *)  method Bit#(8)  chunkLen;
  (* always_ready, result = "chunk_last" *) method Bool     chunkLast;
endinterface

(* synthesize *)
module mkFormalBurstSplit(FormalBurstSplitIfc);
  BurstSplitIfc#(32) dut <- mkBurstSplit(9'd16, 13'd4096);
  Wire#(Bool)     stW  <- mkDWire(False);
  Wire#(Bit#(32)) aW   <- mkDWire(0);
  Wire#(Bit#(8))  lW   <- mkDWire(0);
  Wire#(Bit#(3))  szW  <- mkDWire(2);
  Wire#(Bool)     stpW <- mkDWire(False);

  rule do_s (stW && !dut.hasChunk);
    dut.start(aW, lW, szW);
  endrule

  rule do_t (stpW && dut.hasChunk);
    dut.step;
  endrule

  method Action ctrl(Bool doStart, Bit#(32) inAddr, Bit#(8) inLen, Bit#(3) inSize, Bool doStep);
    stW <= doStart;
    aW <= inAddr;
    lW <= inLen;
    szW <= inSize;
    stpW <= doStep;
  endmethod

  method Bool     hasChunk  = dut.hasChunk;
  method Bit#(32) chunkAddr = dut.chunk.addr;
  method Bit#(8)  chunkLen  = dut.chunk.len;
  method Bool     chunkLast = dut.chunk.lastSub;
endmodule

endpackage
"""


BURST_SPLIT_SV = """module formal_burst_split(
  input wire        clk,
  input wire        do_start,
  input wire [31:0] in_addr,
  input wire [7:0]  in_len,
  input wire [2:0]  in_size,
  input wire        do_step
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);

  wire        has_chunk;
  wire [31:0] chunk_addr;
  wire [7:0]  chunk_len;
  wire        chunk_last;

  mkFormalBurstSplit dut (
    .CLK(clk),
    .RST_N(rst_n),
    .do_start(do_start),
    .in_addr(in_addr),
    .in_len(in_len),
    .in_size(in_size),
    .do_step(do_step),
    .has_chunk(has_chunk),
    .chunk_addr(chunk_addr),
    .chunk_len(chunk_len),
    .chunk_last(chunk_last)
  );

  reg        f_active = 1'b0;
  reg [31:0] f_addr   = 32'd0;
  reg [8:0]  f_rem    = 9'd0;
  reg [2:0]  f_sz     = 3'd2;

  wire [31:0] align_mask = (32'd1 << in_size) - 32'd1;
  wire [8:0]  beats      = {1'b0, chunk_len} + 9'd1;
  wire [31:0] span       = ({23'd0, beats} << f_sz) - 32'd1;
  wire [31:0] end_byte   = chunk_addr + span;

  always @(*) begin
    assume (in_size <= 3'd3);
    assume ((in_addr & align_mask) == 32'd0);
    if (!rst_n) begin
      assume (!do_start && !do_step);
    end
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt <= f_rst_cnt + 2'd1;
      f_active  <= 1'b0;
      f_addr    <= 32'd0;
      f_rem     <= 9'd0;
      f_sz      <= 3'd2;
    end else begin
      assert (has_chunk == f_active);
      if (has_chunk) begin
        assert (chunk_len < 8'd16);
        assert (chunk_addr == f_addr);
        assert (beats <= f_rem);
        assert (chunk_last == (beats == f_rem));
        assert (chunk_addr[31:12] == end_byte[31:12]);
      end

      if (do_start && !f_active) begin
        f_active <= 1'b1;
        f_addr   <= in_addr;
        f_rem    <= {1'b0, in_len} + 9'd1;
        f_sz     <= in_size;
      end else if (do_step && f_active) begin
        if (chunk_last) begin
          f_active <= 1'b0;
          f_rem    <= 9'd0;
        end else begin
          f_addr <= f_addr + ({23'd0, beats} << f_sz);
          f_rem  <= f_rem - beats;
        end
      end
    end
  end
endmodule
"""


TOKEN_BUCKET_BSV = """package FormalTokenBucket;

import TokenBucketQos::*;

interface FormalTokenBucketIfc;
  (* always_ready, always_enabled, prefix = "" *)
  method Action ctrl(
    (* port = "do_consume" *) Bool      doConsume,
    (* port = "in_refill" *)  UInt#(16) inRefill
  );
  (* always_ready, result = "allow" *)  method Bool      allow;
  (* always_ready, result = "tokens" *) method UInt#(16) tokens;
endinterface

(* synthesize *)
module mkFormalTokenBucket(FormalTokenBucketIfc);
  Wire#(UInt#(16)) refW <- mkDWire(0);
  Wire#(Bool)      conW <- mkDWire(False);
  TokenBucketIfc dut <- mkTokenBucketQos(TokenBucketCfg { burstMax: 16'd8, refill: refW });

  rule do_c (conW);
    dut.consume;
  endrule

  method Action ctrl(Bool doConsume, UInt#(16) inRefill);
    conW <= doConsume;
    refW <= inRefill;
  endmethod

  method Bool      allow  = dut.allow;
  method UInt#(16) tokens = dut.tokens;
endmodule

endpackage
"""


TOKEN_BUCKET_SV = """module formal_token_bucket(
  input wire        clk,
  input wire        do_consume,
  input wire [15:0] in_refill
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);

  wire        allow;
  wire [15:0] tokens;

  mkFormalTokenBucket dut (
    .CLK(clk),
    .RST_N(rst_n),
    .do_consume(do_consume),
    .in_refill(in_refill),
    .allow(allow),
    .tokens(tokens)
  );

  reg [15:0] f_tok = 16'd8;
  wire [15:0] f_base = (do_consume && (f_tok > 16'd0)) ? (f_tok - 16'd1) : f_tok;
  wire [15:0] f_sum  = f_base + in_refill;
  wire [15:0] f_next = (f_sum > 16'd8) ? 16'd8 : f_sum;

  always @(*) begin
    assume (in_refill <= 16'd3);
    if (!rst_n) begin
      assume (!do_consume && (in_refill == 16'd0));
    end
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt <= f_rst_cnt + 2'd1;
      f_tok     <= 16'd8;
    end else begin
      assert (tokens <= 16'd8);
      assert (tokens == f_tok);
      assert (allow == (tokens > 16'd0));
      f_tok <= f_next;
    end
  end
endmodule
"""


DMI_SPLIT_BSV = """package FormalDmiSplit;

import Vector::*;
import SocketAbi::*;
import DmiSplit::*;

interface FormalDmiSplitIfc;
  (* always_ready, always_enabled, prefix = "" *)
  method Action ctrl(
    (* port = "req_v" *)     Bool     reqV,
    (* port = "req_a" *)     Bit#(7)  reqA,
    (* port = "req_d" *)     Bit#(32) reqD,
    (* port = "req_op" *)    Bit#(2)  reqOp,
    (* port = "h0_halted" *) Bool     h0Halted,
    (* port = "h1_halted" *) Bool     h1Halted
  );
  (* always_ready, result = "rsp_valid" *) method Bool     rspValid;
  (* always_ready, result = "rdata" *)     method Bit#(32) rdata;
  (* always_ready, result = "dmactive" *)  method Bool     dmactive;
  (* always_ready, result = "sel_hart" *)  method Bit#(1)  selHart;
  (* always_ready, result = "h0_halt" *)   method Bool     h0Halt;
  (* always_ready, result = "h0_resume" *) method Bool     h0Resume;
  (* always_ready, result = "h1_halt" *)   method Bool     h1Halt;
  (* always_ready, result = "h1_resume" *) method Bool     h1Resume;
endinterface

(* synthesize *)
module mkFormalDmiSplit(FormalDmiSplitIfc);
  DebugModuleIfc#(2) dut <- mkDebugModule('h0130_0001);

  method Action ctrl(Bool reqV, Bit#(7) reqA, Bit#(32) reqD, Bit#(2) reqOp, Bool h0Halted, Bool h1Halted);
    DmiOp op = (reqOp == 2'd1) ? DmiOpRead : ((reqOp == 2'd2) ? DmiOpWrite : DmiOpNop);
    dut.dmi.req(reqV, reqA, reqD, op);
    dut.harts[0].status(h0Halted);
    dut.harts[1].status(h1Halted);
  endmethod

  method Bool     rspValid = dut.dmi.rspValid;
  method Bit#(32) rdata    = dut.dmi.rdata;
  method Bool     dmactive = dut.dmactive;
  method Bit#(1)  selHart  = dut.selectedHart;
  method Bool     h0Halt   = dut.harts[0].haltreq;
  method Bool     h0Resume = dut.harts[0].resumereq;
  method Bool     h1Halt   = dut.harts[1].haltreq;
  method Bool     h1Resume = dut.harts[1].resumereq;
endmodule

endpackage
"""


DMI_SPLIT_SV = """module formal_dmi_split(
  input wire        clk,
  input wire        req_v,
  input wire [6:0]  req_a,
  input wire [31:0] req_d,
  input wire [1:0]  req_op,
  input wire        h0_halted,
  input wire        h1_halted
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);

  wire        rsp_valid;
  wire [31:0] rdata;
  wire        dmactive;
  wire        sel_hart;
  wire        h0_halt;
  wire        h0_resume;
  wire        h1_halt;
  wire        h1_resume;

  mkFormalDmiSplit dut (
    .CLK(clk),
    .RST_N(rst_n),
    .req_v(req_v),
    .req_a(req_a),
    .req_d(req_d),
    .req_op(req_op),
    .h0_halted(h0_halted),
    .h1_halted(h1_halted),
    .rsp_valid(rsp_valid),
    .rdata(rdata),
    .dmactive(dmactive),
    .sel_hart(sel_hart),
    .h0_halt(h0_halt),
    .h0_resume(h0_resume),
    .h1_halt(h1_halt),
    .h1_resume(h1_resume)
  );

  reg        f_act          = 1'b0;
  reg        f_sel          = 1'b0;
  reg [31:0] f_data0        = 32'd0;
  reg        f_expect_rsp   = 1'b0;
  reg        f_expect_id    = 1'b0;
  reg        f_expect_data0 = 1'b0;
  reg [31:0] f_rd_data0     = 32'd0;

  always @(*) begin
    assume (req_op <= 2'd2);
    if (!rst_n) begin
      assume (!req_v && (req_op == 2'd0));
    end
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt      <= f_rst_cnt + 2'd1;
      f_act          <= 1'b0;
      f_sel          <= 1'b0;
      f_data0        <= 32'd0;
      f_expect_rsp   <= 1'b0;
      f_expect_id    <= 1'b0;
      f_expect_data0 <= 1'b0;
      f_rd_data0     <= 32'd0;
    end else begin
      assert (dmactive == f_act);
      assert (sel_hart == f_sel);
      assert (rsp_valid == f_expect_rsp);
      if (!dmactive) begin
        assert (!h0_halt && !h0_resume && !h1_halt && !h1_resume);
      end
      if (f_expect_id) begin
        assert (rsp_valid && (rdata == 32'h0130_0001));
      end
      if (f_expect_data0) begin
        assert (rsp_valid && (rdata == f_rd_data0));
      end

      f_expect_rsp   <= 1'b0;
      f_expect_id    <= 1'b0;
      f_expect_data0 <= 1'b0;
      if (req_v && (req_op != 2'd0)) begin
        f_expect_rsp <= 1'b1;
        if (req_op == 2'd2) begin
          if (req_a == 7'h04) begin
            f_data0 <= req_d;
          end else if (req_a == 7'h10) begin
            f_act <= req_d[0];
            if (req_d[25:16] < 10'd2) begin
              f_sel <= req_d[16];
            end
          end
        end else if (req_op == 2'd1) begin
          if (req_a == 7'h12) begin
            f_expect_id <= 1'b1;
          end else if (req_a == 7'h04) begin
            f_expect_data0 <= 1'b1;
            f_rd_data0     <= f_data0;
          end
        end
      end
    end
  end
endmodule
"""


def _run_sby(work: pathlib.Path, sby_file: str, env: dict[str, str], expect_pass: bool) -> None:
    res = subprocess.run(["sby", "-f", sby_file], cwd=work, env=env, capture_output=True, text=True, timeout=180)
    if expect_pass:
        if res.returncode != 0 or "DONE (PASS" not in res.stdout:
            print((res.stdout + res.stderr)[-1500:], file=sys.stderr)
            raise AssertionError(f"{sby_file}: expected PASS, got rc={res.returncode}")
    else:
        failed = res.returncode != 0 and ("DONE (FAIL" in res.stdout or "Status: FAILED" in res.stdout)
        if not failed:
            print((res.stdout + res.stderr)[-1500:], file=sys.stderr)
            raise AssertionError(f"{sby_file}: MUTATION SURVIVED (rc={res.returncode})")


def _run_async_fifo(xr_repos: pathlib.Path, env: dict[str, str], solver: str) -> None:
    src_fifo = xr_repos / "xrchan" / "hwsrc" / "AsyncFifoGray.v"
    assert src_fifo.is_file(), f"Missing Wave-4 source: {src_fifo}"
    with tempfile.TemporaryDirectory(prefix="xr_w4_fifo_") as td:
        w = pathlib.Path(td)
        shutil.copy2(src_fifo, w / "AsyncFifoGray.v")
        (w / "async_fifo.sby").write_text(
            f"[options]\nmode prove\ndepth 10\n\n[engines]\nsmtbmc {solver}\n\n"
            "[script]\nread -formal -DFORMAL AsyncFifoGray.v\n"
            "chparam -set DW 8 -set AW 2 AsyncFifoGray\nprep -top AsyncFifoGray\n\n"
            "[files]\nAsyncFifoGray.v\n",
            encoding="utf-8",
            newline="\n",
        )
        _run_sby(w, "async_fifo.sby", env, expect_pass=True)

        orig = (w / "AsyncFifoGray.v").read_text(encoding="utf-8")
        needle = "wbin_n ^ (wbin_n >> 1)"
        assert needle in orig, f"Mutation needle not found in {src_fifo}"
        (w / "AsyncFifoGray_mut.v").write_text(orig.replace(needle, "wbin_n", 1), encoding="utf-8", newline="\n")
        (w / "async_fifo_mut.sby").write_text(
            f"[options]\nmode bmc\ndepth 6\n\n[engines]\nsmtbmc {solver}\n\n"
            "[script]\nread -formal -DFORMAL AsyncFifoGray_mut.v\n"
            "chparam -set DW 8 -set AW 2 AsyncFifoGray\nprep -top AsyncFifoGray\n\n"
            "[files]\nAsyncFifoGray_mut.v\n",
            encoding="utf-8",
            newline="\n",
        )
        _run_sby(w, "async_fifo_mut.sby", env, expect_pass=False)
    print(f"[FORMAL_W4] async_fifo: PASS (mode prove, {solver}) + MUTANT KILLED", flush=True)


def _run_bsv_target(
    name: str,
    src_check: pathlib.Path,
    bsv_name: str,
    bsv_src: str,
    bsv_mod: str,
    sv_src: str,
    include_dirs: list[pathlib.Path],
    mut_pattern: str,
    mut_replacement: str,
    env: dict[str, str],
) -> None:
    assert src_check.is_file(), f"Missing Wave-4 source: {src_check}"
    with tempfile.TemporaryDirectory(prefix=f"xr_w4_{name}_") as td:
        w = pathlib.Path(td)
        rtl_dir = w / "rtl"
        b_dir = w / ".bsc"
        rtl_dir.mkdir()
        b_dir.mkdir()

        bsv_path = w / bsv_name
        bsv_path.write_text(bsv_src, encoding="utf-8", newline="\n")
        bsc_path = ":".join([str(d) for d in include_dirs] + ["+"])
        subprocess.run(
            [
                "bsc", "+RTS", "-K512m", "-RTS",
                "-verilog", "-u", "-vdir", str(rtl_dir), "-bdir", str(b_dir),
                "-info-dir", str(b_dir), "-p", bsc_path, "-g", bsv_mod, str(bsv_path),
            ],
            env=env, check=True, stdout=subprocess.DEVNULL,
        )

        rtl_files = sorted(p.name for p in rtl_dir.glob("*.v"))
        assert rtl_files, f"No Verilog emitted for {name}"
        sv_name = f"formal_{name}.sv"
        (w / sv_name).write_text(sv_src, encoding="utf-8", newline="\n")

        read_lines = "\n".join(f"read -formal -DBSV_NO_INITIAL_BLOCKS {f}" for f in rtl_files)
        file_lines = "\n".join(str(rtl_dir / f) for f in rtl_files) + f"\n{w / sv_name}"
        sby_txt = (
            "[options]\nmode prove\n\n"
            "[engines]\nabc pdr\n\n"
            f"[script]\n{read_lines}\nread -formal {sv_name}\nprep -top formal_{name}\n\n"
            f"[files]\n{file_lines}\n"
        )
        sby_name = f"{name}.sby"
        (w / sby_name).write_text(sby_txt, encoding="utf-8", newline="\n")
        _run_sby(w, sby_name, env, expect_pass=True)

        dut_v = rtl_dir / f"{bsv_mod}.v"
        vtxt = dut_v.read_text(encoding="utf-8")
        mut_vtxt, nsubs = re.subn(mut_pattern, mut_replacement, vtxt, count=1, flags=re.S)
        assert nsubs == 1 and mut_vtxt != vtxt, f"DUT RTL mutation pattern not matched in {dut_v}"
        dut_v.write_text(mut_vtxt, encoding="utf-8", newline="\n")
        _run_sby(w, sby_name, env, expect_pass=False)
    print(f"[FORMAL_W4] {name}: PASS (mode prove, abc pdr) + MUTANT KILLED", flush=True)


def main() -> int:
    env, xr_repos, _ = resolve_tool_env()
    solver = "bitwuzla" if shutil.which("bitwuzla", path=env["PATH"]) else "z3"

    _run_async_fifo(xr_repos, env, solver)
    _run_bsv_target(
        name="burst_split",
        src_check=xr_repos / "bridge" / "hwsrc" / "BurstSplit.bsv",
        bsv_name="FormalBurstSplit.bsv",
        bsv_src=BURST_SPLIT_BSV,
        bsv_mod="mkFormalBurstSplit",
        sv_src=BURST_SPLIT_SV,
        include_dirs=[xr_repos / "bridge" / "hwsrc"],
        mut_pattern=r"assign\s+chunk_len\s*=\s*.*?;",
        mut_replacement="assign chunk_len = 8'd20 ;",
        env=env,
    )
    _run_bsv_target(
        name="token_bucket",
        src_check=xr_repos / "noc" / "hwsrc" / "TokenBucketQos.bs",
        bsv_name="FormalTokenBucket.bsv",
        bsv_src=TOKEN_BUCKET_BSV,
        bsv_mod="mkFormalTokenBucket",
        sv_src=TOKEN_BUCKET_SV,
        include_dirs=[xr_repos / "noc" / "hwsrc"],
        mut_pattern=r"assign\s+allow\s*=\s*.*?;",
        mut_replacement="assign allow = 1'b1 ;",
        env=env,
    )
    _run_bsv_target(
        name="dmi_split",
        src_check=xr_repos / "ipdebug" / "packages" / "rvdbg" / "hwsrc" / "DmiSplit.bsv",
        bsv_name="FormalDmiSplit.bsv",
        bsv_src=DMI_SPLIT_BSV,
        bsv_mod="mkFormalDmiSplit",
        sv_src=DMI_SPLIT_SV,
        include_dirs=[
            xr_repos / "ipdebug" / "packages" / "rvdbg" / "hwsrc",
            xr_repos / "xrabi" / "hwsrc",
        ],
        mut_pattern=r"assign\s+dmactive\s*=\s*.*?;",
        mut_replacement="assign dmactive = 1'b0 ;",
        env=env,
    )

    print("WAVE4_FORMAL_SUITE_PASS (4/4 prove, 4/4 mutants killed)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
