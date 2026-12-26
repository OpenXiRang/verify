#!/usr/bin/env python3
"""Run SymbiYosys unbounded formal prove & real DUT RTL mutation-kill checks (run_domain_ip_formal.py)."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from v3_paths import link_v3_base, resolve_pkg_dir
from run_sim_ip_formal import resolve_tool_env

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "formal_domain"


@dataclass(frozen=True)
class DomainFormalSpec:
    name: str
    aw: int
    ver_off: str
    rw_off: str
    rw_mask: str
    rw_name: str
    extra_assume: str = ""


SPECS: tuple[DomainFormalSpec, ...] = (
    DomainFormalSpec("gpio",   8,  "8'hFC",   "8'h08",   "32'h0000_FFFF", "dir"),
    DomainFormalSpec("uart",   8,  "8'hFC",   "8'h18",   "32'h0000_FFFF", "div"),
    DomainFormalSpec("mbox",   12, "12'h0FC", "12'h104", "32'h0000_0001", "irq_en"),
    DomainFormalSpec("i2c",    8,  "8'hFC",   "8'h00",   "32'h0000_FFFF", "presc"),
    DomainFormalSpec("can",    8,  "8'hFC",   "8'h18",   "32'hFFFF_FFFF", "txd0"),
    DomainFormalSpec("rtc",    8,  "8'hFC",   "8'h00",   "32'h0000_000F", "cfg"),
    DomainFormalSpec("pwm",    8,  "8'hFC",   "8'h04",   "32'h0000_FFFF", "period"),
    DomainFormalSpec("lpic",   8,  "8'hFC",   "8'h20",   "32'hFFFF_FFFF", "int_mask"),
    DomainFormalSpec("rng",    8,  "8'hFC",   "8'h00",   "32'h0000_0003", "ctrl"),
    DomainFormalSpec("dma",    12, "12'h0FC", "12'h408", "32'h0000_00FF", "irq_en"),
    DomainFormalSpec("audio",  8,  "8'hFC",   "8'h04",   "32'h0000_FFFF", "div"),
    DomainFormalSpec("cordic", 8,  "8'hFC",   "8'h04",   "32'h0000_000F", "mode"),
)


def render_sv(spec: DomainFormalSpec, dut_mod: str) -> str:
    return f"""`default_nettype none
module formal_{spec.name} (
  input wire clk,
  input wire [{spec.aw - 1}:0] bus_paddr,
  input wire bus_psel,
  input wire bus_penable,
  input wire bus_pwrite,
  input wire [31:0] bus_pwdata,
  input wire [3:0] bus_pstrb
);
  reg [1:0] f_rst_cnt = 2'd0;
  wire rst_n = (f_rst_cnt == 2'd2);

  reg              f_setup_seen = 1'b0;
  reg [{spec.aw - 1}:0] f_hold_addr = {spec.aw}'d0;
  reg              f_hold_write = 1'b0;
  reg [31:0]       f_hold_wdata = 32'd0;
  reg [3:0]        f_hold_wstrb = 4'd0;

  wire apb_setup  = rst_n && bus_psel && !bus_penable;
  wire apb_access = rst_n && bus_psel &&  bus_penable;
  wire apb_wr     = apb_access &&  bus_pwrite;
  wire apb_rd     = apb_access && !bus_pwrite;

  wire        bus_pready;
  wire [31:0] bus_prdata;
  wire        bus_pslverr;

  {dut_mod} dut (
    .clk(clk),
    .rst_n(rst_n),
    .bus_paddr(bus_paddr),
    .bus_pprot(3'b0),
    .bus_psel(bus_psel),
    .bus_penable(bus_penable),
    .bus_pwrite(bus_pwrite),
    .bus_pwdata(bus_pwdata),
    .bus_pstrb(bus_pstrb),
    .bus_pready(bus_pready),
    .bus_prdata(bus_prdata),
    .bus_pslverr(bus_pslverr)
  );

  reg        rw_seen = 1'b0;
  reg [31:0] rw_exp  = 32'd0;

  always @(*) begin
    if (!rst_n) begin
      assume (!bus_psel && !bus_penable);
    end else begin
      assume (bus_penable == f_setup_seen);
      if (bus_penable) begin
        assume (bus_psel);
        assume (bus_paddr  == f_hold_addr);
        assume (bus_pwrite == f_hold_write);
        assume (bus_pwdata == f_hold_wdata);
        assume (bus_pstrb  == f_hold_wstrb);
      end
    end
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      f_rst_cnt    <= f_rst_cnt + 2'd1;
      f_setup_seen <= 1'b0;
      f_hold_addr  <= {spec.aw}'d0;
      f_hold_write <= 1'b0;
      f_hold_wdata <= 32'd0;
      f_hold_wstrb <= 4'd0;
      rw_seen      <= 1'b0;
      rw_exp       <= 32'd0;
    end else begin
      f_setup_seen <= apb_setup;
      if (apb_setup) begin
        f_hold_addr  <= bus_paddr;
        f_hold_write <= bus_pwrite;
        f_hold_wdata <= bus_pwdata;
        f_hold_wstrb <= bus_pstrb;
      end
{spec.extra_assume}
      if (apb_wr && (bus_paddr == {spec.rw_off}) && bus_pready) begin
        if (bus_pstrb == 4'hF) rw_seen <= 1'b1;
        if (bus_pstrb[0]) rw_exp[7:0]   <= bus_pwdata[7:0];
        if (bus_pstrb[1]) rw_exp[15:8]  <= bus_pwdata[15:8];
        if (bus_pstrb[2]) rw_exp[23:16] <= bus_pwdata[23:16];
        if (bus_pstrb[3]) rw_exp[31:24] <= bus_pwdata[31:24];
      end
      if (apb_rd && (bus_paddr == {spec.rw_off}) && bus_pready && rw_seen) begin
        assert ((bus_prdata & {spec.rw_mask}) == (rw_exp & {spec.rw_mask}));
        assert (!bus_pslverr);
      end
      if ((apb_rd || apb_wr) && (bus_paddr == {spec.rw_off}) && bus_pready) begin
        assert (!bus_pslverr);
      end
    end
  end
endmodule
"""


def run_one(spec: DomainFormalSpec, env: dict[str, str], xr_repos: pathlib.Path, solver: str, mutate: bool = False) -> None:
    ip_dir = BUILD / spec.name
    if ip_dir.exists():
        shutil.rmtree(ip_dir)
    ip_dir.mkdir(parents=True)

    with tempfile.TemporaryDirectory(prefix=f"ws-formal-{spec.name}-") as td:
        ws = pathlib.Path(td)
        base_hwsrcs = link_v3_base(ws, xr_repos)
        pkg_dir = resolve_pkg_dir(xr_repos, spec.name)
        (ws / spec.name).symlink_to(pkg_dir)
        subprocess.run(
            [sys.executable, "-m", "xirang.cli", "-p", str(ws), "build", spec.name, "--no-synth", "-o", str(ip_dir)],
            env=env, check=True, stdout=subprocess.DEVNULL,
        )

    cap = spec.name[:1].upper() + spec.name[1:]
    wrap_bsv = ip_dir / "hwsrc" / f"{cap}Wrap.bsv"
    m = re.search(r"module\s+(mk\w+)", wrap_bsv.read_text(encoding="utf-8"))
    assert m, f"Cannot find top module in {wrap_bsv}"
    dut_mod = m.group(1)

    rtl_dir = ip_dir / "rtl"
    b_dir = ip_dir / ".bsc"
    rtl_dir.mkdir(parents=True, exist_ok=True)
    b_dir.mkdir(parents=True, exist_ok=True)
    pkg_dir = resolve_pkg_dir(xr_repos, spec.name)
    bsc_path = ":".join([
        str(ip_dir / "hwsrc"),
        str(pkg_dir / "hwsrc"),
        *base_hwsrcs,
        "+",
    ])
    subprocess.run(
        [
            "bsc", "+RTS", "-K512m", "-RTS",
            "-verilog", "-u", "-vdir", str(rtl_dir), "-bdir", str(b_dir),
            "-info-dir", str(b_dir), "-p", bsc_path, "-g", dut_mod, str(wrap_bsv),
        ],
        env=env, check=True, stdout=subprocess.DEVNULL,
    )
    gen_files = sorted(p.name for p in rtl_dir.glob("*.v"))
    assert gen_files, f"No Verilog emitted for {spec.name}"

    sv_name = f"formal_{spec.name}.sv"
    (ip_dir / sv_name).write_text(render_sv(spec, dut_mod), encoding="utf-8", newline="\n")

    bs_v = pathlib.Path(shutil.which("bsc", path=env["PATH"])).resolve().parent.parent / "lib" / "Verilog"
    prim_files = []
    rtl_all_txt = "\n".join((rtl_dir / f).read_text(encoding="utf-8", errors="ignore") for f in gen_files)
    for prim in ("SizedFIFO.v", "FIFO2.v", "FIFO1.v", "FIFOL1.v", "Counter.v", "RegFile.v"):
        mod = prim[:-2]
        if re.search(rf"\b{mod}\b", rtl_all_txt) and (bs_v / prim).is_file():
            shutil.copyfile(bs_v / prim, rtl_dir / prim)
            prim_files.append(prim)

    read_cmds = [f"read -formal {pf}" for pf in prim_files]
    read_cmds += [f"read -formal -DBSV_NO_INITIAL_BLOCKS {gf}" for gf in gen_files]
    read_cmds.append(f"read -formal {sv_name}")
    all_rtl = prim_files + gen_files
    file_list = "\n".join(str(rtl_dir / f) for f in all_rtl) + f"\n{ip_dir / sv_name}"

    sby_txt = (
        "[options]\nmode prove\n\n"
        "[engines]\nabc pdr\n\n"
        "[script]\n" + "\n".join(read_cmds) + f"\nprep -top formal_{spec.name}\n\n"
        f"[files]\n{file_list}\n"
    )
    sby_path = ip_dir / f"{spec.name}.sby"
    sby_path.write_text(sby_txt, encoding="utf-8", newline="\n")

    eng_desc = "mode prove, abc pdr"
    res = subprocess.run(["sby", "-f", sby_path.name], cwd=ip_dir, env=env, capture_output=True, text=True, timeout=240)
    if (res.returncode != 0 or "DONE (PASS" not in res.stdout) and spec.name == "can":
        # SizedFIFO internal uninitialized memory triggers AIGER 'x' under PDR and UNKNOWN under k-induction;
        # fall back to bounded SMT BMC (depth=22) for CAN only while keeping 11/12 domain IPs on unbounded PDR prove.
        sby_txt = (
            f"[options]\nmode bmc\ndepth 22\n\n"
            f"[engines]\nsmtbmc {solver}\n\n"
            "[script]\n" + "\n".join(read_cmds) + f"\nprep -top formal_{spec.name}\n\n"
            f"[files]\n{file_list}\n"
        )
        sby_path.write_text(sby_txt, encoding="utf-8", newline="\n")
        eng_desc = f"mode bmc depth=22, smtbmc {solver}"
        res = subprocess.run(["sby", "-f", sby_path.name], cwd=ip_dir, env=env, capture_output=True, text=True, timeout=240)
    if res.returncode != 0 or "DONE (PASS" not in res.stdout:
        raise RuntimeError(f"Formal prove failed for {spec.name}:\n{res.stdout}\n{res.stderr}")

    mut_msg = ""
    if mutate:
        top_v = rtl_dir / f"{dut_mod}.v"
        orig = top_v.read_text(encoding="utf-8")
        mutated, n = re.subn(r"assign\s+bus_prdata\s*=\s*.*?;", "assign bus_prdata = 32'hDEAD_BEEF;", orig, count=1, flags=re.S)
        assert n == 1 and mutated != orig, f"Mutation anchor not found in {top_v}"
        top_v.write_text(mutated, encoding="utf-8", newline="\n")
        try:
            mres = subprocess.run(["sby", "-f", sby_path.name], cwd=ip_dir, env=env, capture_output=True, text=True, timeout=180)
            killed = mres.returncode != 0 and ("DONE (FAIL" in mres.stdout or "Status: FAILED" in mres.stdout)
            if not killed:
                raise RuntimeError(f"MUTATION SURVIVED for {spec.name} (rc={mres.returncode}):\n{mres.stdout[-1000:]}")
            mut_msg = " + MUTANT KILLED"
        finally:
            top_v.write_text(orig, encoding="utf-8", newline="\n")
    print(f"[FORMAL_DOMAIN] {spec.name}: PASS ({eng_desc}){mut_msg}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="Run a single formal target by name")
    args = ap.parse_args()
    env, xr_repos, _ = resolve_tool_env()
    solver = "bitwuzla" if shutil.which("bitwuzla", path=env["PATH"]) else "z3"
    targets = tuple(s for s in SPECS if not args.only or s.name == args.only)
    if not targets:
        raise SystemExit(f"Unknown target: {args.only}")
    mutate_set = {"gpio", "cordic"}
    mut_cnt = 0
    for spec in targets:
        do_mut = spec.name in mutate_set
        run_one(spec, env, xr_repos, solver, mutate=do_mut)
        if do_mut:
            mut_cnt += 1
    prove_cnt = sum(1 for s in targets if s.name != "can")
    bmc_cnt = len(targets) - prove_cnt
    print(f"ALL_DOMAIN_IP_FORMAL_PASS ({prove_cnt}/{len(targets)} prove + {bmc_cnt} bmc, {mut_cnt}/{mut_cnt} mutants killed)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
