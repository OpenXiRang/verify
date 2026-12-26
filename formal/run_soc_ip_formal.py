#!/usr/bin/env python3
"""Run SymbiYosys unbounded formal prove & real DUT RTL mutation-kill checks (run_soc_ip_formal.py)."""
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

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from run_sim_ip_formal import resolve_tool_env

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "formal_soc"


@dataclass(frozen=True)
class SocFormalSpec:
    name: str
    aw: int
    has_irq: bool
    decls: str
    updates: str
    asserts: str


SPECS: tuple[SocFormalSpec, ...] = (
    SocFormalSpec(
        name="alerthdl",
        aw=8,
        has_irq=True,
        decls="""  reg        regwen_locked = 1'b0;
  reg        cfg_snap_seen = 1'b0;
  reg [31:0] locked_cfg    = 32'd0;
  reg        esc_seen      = 1'b0;""",
        updates="""      if (apb_wr && (bus_paddr == 8'h00) && bus_pstrb[0] && !bus_pwdata[0])
        regwen_locked <= 1'b1;
      if (apb_rd && (bus_paddr == 8'h08) && regwen_locked && !cfg_snap_seen) begin
        cfg_snap_seen <= 1'b1;
        locked_cfg    <= bus_prdata;
      end
      if (apb_rd && (bus_paddr == 8'h10) && bus_prdata[0])
        esc_seen <= 1'b1;""",
        asserts="""      if (apb_rd && (bus_paddr == 8'h00) && regwen_locked)
        assert (bus_prdata[0] == 1'b0);
      if (apb_rd && (bus_paddr == 8'h08) && cfg_snap_seen)
        assert (bus_prdata == locked_cfg);
      if (apb_rd && (bus_paddr == 8'h10) && esc_seen)
        assert (bus_prdata[0] == 1'b1);""",
    ),
    SocFormalSpec(
        name="lcctrl",
        aw=8,
        has_irq=True,
        decls="""  reg [3:0] max_state  = 4'd0;
  reg       scrap_seen = 1'b0;""",
        updates="""      if (apb_rd && (bus_paddr == 8'h10)) begin
        if (bus_prdata[3:0] >= max_state)
          max_state <= bus_prdata[3:0];
        if (bus_prdata[3:0] == 4'd5)
          scrap_seen <= 1'b1;
      end""",
        asserts="""      if (apb_rd && (bus_paddr == 8'h10)) begin
        assert (bus_prdata[3:0] <= 4'd5);
        assert (bus_prdata[3:0] >= max_state);
        if (bus_prdata[3:0] == 4'd5)
          assert (bus_prdata[5:4] == 2'b00);
        if (scrap_seen)
          assert (bus_prdata[3:0] == 4'd5);
      end""",
    ),
    SocFormalSpec(
        name="otbn",
        aw=8,
        has_irq=True,
        decls="  reg lock_seen = 1'b0;",
        updates="""      if (apb_rd && (bus_paddr == 8'h18) && bus_prdata[2])
        lock_seen <= 1'b1;""",
        asserts="""      if (apb_rd && (bus_paddr == 8'h18)) begin
        if (bus_prdata[2])
          assert (bus_prdata[1] == 1'b0);
        if (lock_seen)
          assert (bus_prdata[2] == 1'b1);
      end
      if (apb_rd && (bus_paddr == 8'h14) && lock_seen)
        assert (bus_prdata == 32'h0);""",
    ),
    SocFormalSpec(
        name="evunit",
        aw=8,
        has_irq=True,
        decls="""  reg ever_mask_nz = 1'b0;
  reg ever_bar_nz  = 1'b0;""",
        updates="""      if (apb_wr && (bus_paddr == 8'h04) && (bus_pwdata != 32'h0))
        ever_mask_nz <= 1'b1;
      if (apb_wr && (bus_paddr == 8'h14) && (bus_pwdata[7:0] != 8'h0))
        ever_bar_nz <= 1'b1;""",
        asserts="""      if (!ever_mask_nz) begin
        assert (irq == 1'b0);
        if (apb_rd && (bus_paddr == 8'h18))
          assert (bus_prdata[0] == 1'b0);
      end
      if (!ever_bar_nz && apb_rd && (bus_paddr == 8'h18))
        assert (bus_prdata[1] == 1'b0);""",
    ),
    SocFormalSpec(
        name="rocc",
        aw=8,
        has_irq=True,
        decls="""  reg ever_op = 1'b0;
  reg ever_xd = 1'b0;""",
        updates="""      if (apb_wr && (bus_paddr == 8'h04)) begin
        if (bus_pstrb[0] && ((bus_pwdata[6:0] == 7'h0B) || (bus_pwdata[6:0] == 7'h2B)))
          ever_op <= 1'b1;
        if (bus_pstrb[1] && bus_pwdata[14])
          ever_xd <= 1'b1;
      end""",
        asserts="""      if (!ever_op || !ever_xd) begin
        assert (irq == 1'b0);
        if (apb_rd && (bus_paddr == 8'h18))
          assert (bus_prdata[0] == 1'b0);
      end""",
    ),
    SocFormalSpec(
        name="tsi",
        aw=8,
        has_irq=True,
        decls="  reg [7:0] commit_bound = 8'd0;",
        updates="""      if (apb_wr && (bus_paddr == 8'h10) &&
          (bus_pwdata[7:0] == 8'h01) && (commit_bound < 8'hFF))
        commit_bound <= commit_bound + 8'd1;""",
        asserts="""      if (apb_rd && (bus_paddr == 8'h18)) begin
        assert (bus_prdata[11:4] <= 8'd8);
        assert (bus_prdata[19:12] <= commit_bound);
      end""",
    ),
)


def render_sv(spec: SocFormalSpec, dut_mod: str) -> str:
    dut_irq = ",\n    .irq(irq)" if spec.has_irq else ""
    irq_wire = "\n  wire irq;" if spec.has_irq else ""

    return f"""module formal_{spec.name}(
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
  wire        bus_pslverr;{irq_wire}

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
    .bus_pslverr(bus_pslverr){dut_irq}
  );

{spec.decls}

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
    end else begin
      f_setup_seen <= apb_setup;
      if (apb_setup) begin
        f_hold_addr  <= bus_paddr;
        f_hold_write <= bus_pwrite;
        f_hold_wdata <= bus_pwdata;
        f_hold_wstrb <= bus_pstrb;
      end
{spec.updates}
{spec.asserts}
    end
  end
endmodule
"""


def _copy_bsc_prims(rtl_dir: pathlib.Path, env: dict[str, str], gen_files: list[str]) -> list[str]:
    bsc_bin = shutil.which("bsc", path=env["PATH"])
    assert bsc_bin, "bsc not found"
    bs_v = pathlib.Path(bsc_bin).resolve().parent.parent / "lib" / "Verilog"
    all_txt = "\n".join((rtl_dir / f).read_text(encoding="utf-8", errors="ignore") for f in gen_files)
    prims: list[str] = []
    for prim in ("SizedFIFO.v", "FIFO2.v", "FIFO1.v", "FIFOL1.v", "Counter.v", "RegFile.v"):
        mod = prim[:-2]
        if re.search(rf"\b{mod}\b", all_txt) and (bs_v / prim).is_file():
            shutil.copy2(bs_v / prim, rtl_dir / prim)
            prims.append(prim)
    return prims


MUTATE_SPEC: dict[str, tuple[str, str]] = {
    "alerthdl": (r"assign\s+bus_prdata\s*=\s*.*?;", "assign bus_prdata = 32'hFFFF_FFFF;"),
    "evunit":   (r"assign\s+irq\s*=\s*.*?;",        "assign irq = 1'b1;"),
}


def run_one(spec: SocFormalSpec, env: dict[str, str], xr_repos: pathlib.Path, solver: str, mutate: bool = False) -> None:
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
    prim_files = _copy_bsc_prims(rtl_dir, env, gen_files)

    sv_name = f"formal_{spec.name}.sv"
    (ip_dir / sv_name).write_text(render_sv(spec, dut_mod), encoding="utf-8", newline="\n")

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

    res = subprocess.run(["sby", "-f", sby_path.name], cwd=ip_dir, env=env, capture_output=True, text=True, timeout=240)
    if res.returncode != 0 or "DONE (PASS" not in res.stdout:
        raise RuntimeError(f"Formal prove failed for {spec.name}:\n{res.stdout}\n{res.stderr}")

    mut_msg = ""
    if mutate:
        pat, rep = MUTATE_SPEC[spec.name]
        top_v = rtl_dir / f"{dut_mod}.v"
        orig = top_v.read_text(encoding="utf-8")
        mutated, nsubs = re.subn(pat, rep, orig, count=1, flags=re.S)
        assert nsubs == 1 and mutated != orig, f"DUT RTL mutation anchor not found in {top_v}"
        top_v.write_text(mutated, encoding="utf-8", newline="\n")
        try:
            mres = subprocess.run(["sby", "-f", sby_path.name], cwd=ip_dir, env=env, capture_output=True, text=True, timeout=180)
            killed = mres.returncode != 0 and ("DONE (FAIL" in mres.stdout or "Status: FAILED" in mres.stdout)
            if not killed:
                raise RuntimeError(f"MUTATION SURVIVED for {spec.name} (rc={mres.returncode}):\n{mres.stdout[-1000:]}")
            mut_msg = " + MUTANT KILLED"
        finally:
            top_v.write_text(orig, encoding="utf-8", newline="\n")
    print(f"[FORMAL_SOC] {spec.name}: PASS (mode prove, abc pdr){mut_msg}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(); ap.add_argument('--only', help='Run a single formal target by name'); args = ap.parse_args()
    env, xr_repos, _ = resolve_tool_env()
    solver = "bitwuzla" if shutil.which("bitwuzla", path=env["PATH"]) else "z3"
    targets = tuple(s for s in SPECS if not args.only or s.name == args.only)
    if not targets: raise SystemExit(f'Unknown target: {args.only}')
    mut_cnt = 0
    for spec in targets:
        do_mut = spec.name in MUTATE_SPEC
        run_one(spec, env, xr_repos, solver, mutate=do_mut)
        if do_mut:
            mut_cnt += 1
    print(f"ALL_SOC_IP_FORMAL_PASS ({len(targets)}/{len(targets)} prove, {mut_cnt}/{mut_cnt} mutants killed)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
