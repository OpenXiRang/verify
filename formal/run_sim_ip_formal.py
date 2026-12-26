#!/usr/bin/env python3
"""Run SymbiYosys unbounded formal prove & real DUT RTL mutation-kill checks (run_sim_ip_formal.py)."""
from dataclasses import dataclass
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from v3_paths import link_v3_base, resolve_pkg_dir

ROOT = pathlib.Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "formal"


@dataclass(frozen=True)
class FormalSpec:
    name: str
    aw: int
    has_irq: bool
    irq_pins_width: int
    decls: str
    updates: str
    asserts: str


SPECS: tuple[FormalSpec, ...] = (
    FormalSpec(
        name="efuse",
        aw=8,
        has_irq=False,
        irq_pins_width=0,
        decls="""  reg        ever_lock_cmd = 1'b0;
  reg [31:0] seen_lock = 32'd0;""",
        updates="""      if (apb_wr && (bus_paddr == 8'h08) && bus_pwdata[1])
        ever_lock_cmd <= 1'b1;
      if (apb_rd && (bus_paddr == 8'h14))
        seen_lock <= seen_lock | bus_prdata;""",
        asserts="""      if (apb_rd && (bus_paddr == 8'h14)) begin
        assert ((bus_prdata & seen_lock) == seen_lock);
        if (!ever_lock_cmd)
          assert (bus_prdata == 32'h0);
      end""",
    ),
    FormalSpec(
        name="gic",
        aw=12,
        has_irq=True,
        irq_pins_width=32,
        decls="""  reg ever_gicd_on = 1'b0;
  reg ever_gicc_on = 1'b0;
  reg ever_en      = 1'b0;""",
        updates="""      if (apb_wr && (bus_paddr == 12'h000) && (bus_pwdata[1:0] != 2'b00))
        ever_gicd_on <= 1'b1;
      if (apb_wr && (bus_paddr == 12'h800) && bus_pwdata[0])
        ever_gicc_on <= 1'b1;
      if (apb_wr && (bus_paddr == 12'h100) && (bus_pwdata != 32'h0))
        ever_en <= 1'b1;""",
        asserts="""      if (!ever_gicd_on || !ever_gicc_on || !ever_en)
        assert (irq == 1'b0);""",
    ),
    FormalSpec(
        name="ipmi",
        aw=8,
        has_irq=True,
        irq_pins_width=0,
        decls="  reg ever_irq_en = 1'b0;",
        updates="""      if (apb_wr && (bus_paddr == 8'h1C) && bus_pwdata[0])
        ever_irq_en <= 1'b1;""",
        asserts="""      if (!ever_irq_en)
        assert (irq == 1'b0);""",
    ),
    FormalSpec(
        name="nvme",
        aw=8,
        has_irq=True,
        irq_pins_width=0,
        decls="""  reg ever_cc_en  = 1'b0;
  reg ever_irq_en = 1'b0;""",
        updates="""      if (apb_wr && (bus_paddr == 8'h14) && bus_pwdata[0])
        ever_cc_en <= 1'b1;
      if (apb_wr && (bus_paddr == 8'h74) && (bus_pwdata != 32'h0))
        ever_irq_en <= 1'b1;""",
        asserts="""      if (apb_rd && (bus_paddr == 8'h1C) && !ever_cc_en)
        assert ((bus_prdata[0] == 1'b0) && (bus_prdata[3:2] == 2'b00));
      if (!ever_irq_en)
        assert (irq == 1'b0);""",
    ),
    FormalSpec(
        name="apic",
        aw=8,
        has_irq=True,
        irq_pins_width=16,
        decls="  reg ever_unmask_iowin = 1'b0;",
        updates="""      if (apb_wr && (bus_paddr == 8'h10) && !bus_pwdata[16])
        ever_unmask_iowin <= 1'b1;""",
        asserts="""      if (!ever_unmask_iowin)
        assert (irq == 1'b0);""",
    ),
    FormalSpec(
        name="acpi",
        aw=8,
        has_irq=True,
        irq_pins_width=0,
        decls="""  reg ever_sci_en = 1'b0;
  reg ever_any_en = 1'b0;""",
        updates="""      if (apb_wr && (bus_paddr == 8'h08) && bus_pwdata[0])
        ever_sci_en <= 1'b1;
      if (apb_wr && ((bus_paddr == 8'h04) || (bus_paddr == 8'h24)) && (bus_pwdata != 32'h0))
        ever_any_en <= 1'b1;""",
        asserts="""      if (!ever_sci_en || !ever_any_en)
        assert (irq == 1'b0);""",
    ),
)


def resolve_tool_env() -> tuple[dict[str, str], pathlib.Path, pathlib.Path]:
    env = dict(os.environ)
    home = pathlib.Path.home()
    extra_bins = [
        str(p)
        for p in (home / "tools/oss-cad-suite/bin", home / "tools/bsc/bin")
        if p.is_dir()
    ]
    if extra_bins:
        env["PATH"] = ":".join(extra_bins + [env.get("PATH", "")])

    xr_root = pathlib.Path(env.get("XR_ROOT", home / "xr"))
    if not (xr_root / "xirang/packages").is_dir():
        xr_root = ROOT.parent.parent
    xr_repos = xr_root / "repos"
    xr_pkgs = sorted(str(p / "src") for p in (xr_root / "xirang/packages").iterdir() if (p / "src").is_dir())
    py_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = ":".join(xr_pkgs + ([py_path] if py_path else []))

    sby_bin = shutil.which("sby", path=env["PATH"])
    yosys_bin = shutil.which("yosys", path=env["PATH"])
    bsc_bin = shutil.which("bsc", path=env["PATH"])
    assert sby_bin, f"sby not found on PATH={env['PATH']}"
    assert yosys_bin, f"yosys not found on PATH={env['PATH']}"
    assert bsc_bin, f"bsc not found on PATH={env['PATH']}"
    return env, xr_repos, pathlib.Path(sby_bin)


def render_sv(spec: FormalSpec, dut_mod: str) -> str:
    extra_ports = (
        f",\n  input wire [{spec.irq_pins_width - 1}:0] pins_irq_in"
        if spec.irq_pins_width
        else ""
    )
    dut_pins = (
        ",\n    .pins_irq_in(pins_irq_in)" if spec.irq_pins_width else ""
    )
    dut_irq = ",\n    .irq(irq)" if spec.has_irq else ""
    irq_wire = "\n  wire irq;" if spec.has_irq else ""

    return f"""module formal_{spec.name}(
  input wire clk,
  input wire [{spec.aw - 1}:0] bus_paddr,
  input wire bus_psel,
  input wire bus_penable,
  input wire bus_pwrite,
  input wire [31:0] bus_pwdata,
  input wire [3:0] bus_pstrb{extra_ports}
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
    .bus_pslverr(bus_pslverr){dut_pins}{dut_irq}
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
    "efuse": (r"assign\s+bus_prdata\s*=\s*.*?;", "assign bus_prdata = 32'hDEAD_BEEF;"),
    "gic":   (r"assign\s+irq\s*=\s*.*?;",        "assign irq = 1'b1;"),
}


def run_one(spec: FormalSpec, env: dict[str, str], xr_repos: pathlib.Path, solver: str, mutate: bool = False) -> None:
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
    print(f"[FORMAL_SIM] {spec.name}: PASS (mode prove, abc pdr){mut_msg}", flush=True)


def main() -> int:
    
    env, xr_repos, _ = resolve_tool_env()
    solver = "bitwuzla" if shutil.which("bitwuzla", path=env["PATH"]) else "z3"
    targets = SPECS
    
    mut_cnt = 0
    for spec in targets:
        do_mut = spec.name in MUTATE_SPEC
        run_one(spec, env, xr_repos, solver, mutate=do_mut)
        if do_mut:
            mut_cnt += 1
    print(f"ALL_SIM_IP_FORMAL_PASS ({len(targets)}/{len(targets)} prove, {mut_cnt}/{mut_cnt} mutants killed)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
