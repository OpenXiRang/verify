"""Capture exact RVFI instruction commit trace from OpenXiRang/rvcore RTL via Bluesim."""
import os
import pathlib
import re
import shutil
import subprocess
import sys


def run_rvcore_trace(hexf: pathlib.Path, tohost: int, halt_pc: int, work: pathlib.Path) -> list[dict]:
    repos = pathlib.Path.home() / "xr/repos"
    ws = work / "rvcore_ws"
    if ws.exists():
        shutil.rmtree(ws)
    ws.mkdir(parents=True)
    for dep in ("xrabi", "xrmath", "rvcore"):
        (ws / dep).symlink_to(repos / dep)

    env = os.environ.copy()
    env["PATH"] = f"{pathlib.Path.home() / 'tools/bsc/bin'}:{pathlib.Path.home() / 'xr/xirang/.venv/bin'}:{env.get('PATH', '')}"
    pkg_srcs = [str(p) for p in sorted((pathlib.Path.home() / "xr/xirang/packages").glob("*/src"))]
    if pkg_srcs:
        env["PYTHONPATH"] = ":".join(pkg_srcs + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))

    gen_dir = work / "rvcore_gen"
    if gen_dir.exists():
        shutil.rmtree(gen_dir)
    ran_bin = shutil.which("ran", path=env["PATH"])
    gen_cmd = [ran_bin] if ran_bin else [sys.executable, "-m", "xirang.cli"]
    subprocess.run([*gen_cmd, "gen", "rvcore", "-o", str(gen_dir)], cwd=ws, env=env, check=True)

    tb_dir = work / "rvcore_tb"
    tb_dir.mkdir(parents=True, exist_ok=True)
    (tb_dir / "DiffTb.bsv").write_text(f'''package DiffTb;

import RegFile::*;
import RegIf::*;
import Hart::*;
import RvfiPins::*;

(* synthesize *)
module mkDiffTb(Empty);
  HartIfc#(12, 32) cpu <- mkHart(HartCfg {{ mul: True, amo: False, smode: False, mmu: False,
                                            rvfi: True, imsic: False, zicbom: False, sdtrig: False, pma: False }});
  RegFile#(Bit#(12), Bit#(32)) mem <- mkRegFileLoad("{hexf}", 0, 4095);
  Reg#(Bit#(32)) cyc <- mkReg(0);

  function Bool inMem(Bit#(32) a) = a[31:16] == 16'h8000;
  function Bit#(12) ix(Bit#(32) a) = a[13:2];
  function Bit#(32) merge(Bit#(32) old, Bit#(32) d, Bit#(4) s);
    Bit#(32) m = {{s[3] == 1 ? 8'hFF : 0, s[2] == 1 ? 8'hFF : 0, s[1] == 1 ? 8'hFF : 0, s[0] == 1 ? 8'hFF : 0}};
    return (old & ~m) | (d & m);
  endfunction

  rule tick;
    cyc <= cyc + 1;
    if (cyc > 50000) begin
      $display("TIMEOUT");
      $finish(1);
    end
  endrule

  rule trace (cpu.rvfi.valid);
    $display("RVFI %08h %08h %0d %08h %08h",
             cpu.rvfi.pc_rdata, cpu.rvfi.insn, cpu.rvfi.rd_addr, cpu.rvfi.rd_wdata, cpu.rvfi.pc_wdata);
    if (cpu.rvfi.pc_rdata == 32'h{halt_pc:08x}) begin
      $display("RVCORE_TRACE_DONE");
      $finish(0);
    end
  endrule

  rule fetch;
    Bit#(32) a = cpu.imem.req.addr;
    cpu.imem.ready(cpu.imem.valid);
    cpu.imem.resp(cpu.imem.valid, RegRsp {{ rdata: inMem(a) ? mem.sub(ix(a)) : 0, err: !inMem(a) }});
  endrule

  rule dmem;
    let r = cpu.dmem.req;
    Bit#(32) rd = 0;
    if (cpu.dmem.valid && inMem(r.addr)) begin
      Bit#(32) old = mem.sub(ix(r.addr));
      rd = old;
      if (r.write) mem.upd(ix(r.addr), merge(old, r.wdata, r.wstrb));
    end
    cpu.dmem.ready(cpu.dmem.valid);
    cpu.dmem.resp(cpu.dmem.valid, RegRsp {{ rdata: rd, err: cpu.dmem.valid && !inMem(r.addr) }});
  endrule

  rule plat;
    cpu.irq.irq(False, False, False, False);
    cpu.pins.hartid(0);
    cpu.pins.halt(False);
  endrule
endmodule

endpackage
''', encoding="utf-8")

    bdir = tb_dir / "b"
    bdir.mkdir(exist_ok=True)
    p_flag = f"+:{gen_dir}/hwsrc:{ws}/xrabi/hwsrc:{ws}/xrmath/hwsrc:{ws}/rvcore/hwsrc:{tb_dir}"
    subprocess.run(["bsc", "-sim", "-u", "-g", "mkDiffTb", "-p", p_flag, "-bdir", str(bdir), "-simdir", str(bdir), str(tb_dir / "DiffTb.bsv")], env=env, check=True)
    sim_bin = bdir / "sim_diff"
    subprocess.run(["bsc", "-sim", "-e", "mkDiffTb", "-o", str(sim_bin), "-bdir", str(bdir), "-simdir", str(bdir)], env=env, check=True)
    res = subprocess.run([str(sim_bin)], env=env, capture_output=True, text=True, check=True)
    assert "RVCORE_TRACE_DONE" in res.stdout, res.stdout

    commits = []
    for line in res.stdout.splitlines():
        m = re.match(r"^RVFI ([0-9a-f]{8}) ([0-9a-f]{8}) (\d+) ([0-9a-f]{8}) ([0-9a-f]{8})$", line.strip())
        if m:
            pc = int(m.group(1), 16)
            if pc == halt_pc:
                break
            commits.append({
                "pc": pc,
                "insn": int(m.group(2), 16),
                "rd": int(m.group(3)),
                "wdata": int(m.group(4), 16),
            })
    return commits
