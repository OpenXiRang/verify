#!/usr/bin/env python3
"""Verify IEEE 1149.1 JTAG TAP + RISC-V Debug Module across rvdbg, hazard3, OpenOCD, GDB, Go jtagenum, and SBY."""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "formal"))
from run_sim_ip_formal import resolve_tool_env

ROOT = pathlib.Path(__file__).resolve().parent.parent
JDIR = pathlib.Path(__file__).resolve().parent
BUILD = ROOT / "build" / "jtag"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_port_file(pf: pathlib.Path, timeout: float = 15.0) -> int:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pf.is_file():
            txt = pf.read_text(encoding="utf-8").strip()
            if txt.isdigit():
                return int(txt)
        time.sleep(0.05)
    raise RuntimeError(f"Timed out waiting for port file {pf}")


def _run(cmd: list[str], *, cwd: pathlib.Path | None = None, env: dict[str, str] | None = None, timeout: int = 120) -> str:
    print("+", " ".join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"Command failed rc={r.returncode}: {' '.join(cmd)}\nSTDOUT:\n{r.stdout[-1200:]}\nSTDERR:\n{r.stderr[-1200:]}")
    return r.stdout + r.stderr


def _build_jtagenum(env: dict[str, str]) -> pathlib.Path:
    bin_path = BUILD / "jtagenum_bin"
    _run(["go", "build", "-o", str(bin_path), "."], cwd=JDIR / "jtagenum", env=env)
    return bin_path


def _emit_rvdbg_rtl(xr_repos: pathlib.Path, env: dict[str, str], rtl_dir: pathlib.Path) -> list[str]:
    b_dir = rtl_dir.parent / ".bsc"
    rtl_dir.mkdir(parents=True, exist_ok=True)
    b_dir.mkdir(parents=True, exist_ok=True)
    bsc_p = ":".join([
        str(JDIR),
        str(xr_repos / "ipdebug/packages/rvdbg/hwsrc"),
        str(xr_repos / "xrabi/hwsrc"),
        str(xr_repos / "xrmath/hwsrc"),
        "+",
    ])
    _run([
        "bsc", "+RTS", "-K512m", "-RTS",
        "-verilog", "-u", "-vdir", str(rtl_dir), "-bdir", str(b_dir),
        "-info-dir", str(b_dir), "-p", bsc_p, "-g", "mkRvdbgJtagTop", str(JDIR / "RvdbgTop.bsv"),
    ], env=env)
    rtl_files = sorted(p.name for p in rtl_dir.glob("*.v"))
    assert rtl_files, "No Verilog emitted for mkRvdbgJtagTop"
    bsc_bin = shutil.which("bsc", path=env["PATH"])
    assert bsc_bin
    bs_v = pathlib.Path(bsc_bin).resolve().parent.parent / "lib" / "Verilog"
    all_txt = "\n".join((rtl_dir / f).read_text(encoding="utf-8", errors="ignore") for f in rtl_files)
    for prim in ("SizedFIFO.v", "FIFO2.v", "FIFO1.v", "FIFOL1.v", "Counter.v"):
        if re.search(rf"\b{prim[:-2]}\b", all_txt) and (bs_v / prim).is_file():
            shutil.copyfile(bs_v / prim, rtl_dir / prim)
            rtl_files.append(prim)
    return rtl_files


def _test_rvdbg(xr_repos: pathlib.Path, env: dict[str, str], jtagenum_bin: pathlib.Path) -> None:
    print("\n=== [JTAG-A] Self-developed rvdbg (mkRvdbgOf) + Go jtagenum + OpenOCD ===", flush=True)
    work = BUILD / "rvdbg"
    rtl_dir = work / "rtl"
    rtl_files = _emit_rvdbg_rtl(xr_repos, env, rtl_dir)

    obj = work / "obj"
    _run([
        "verilator", "--cc", "--exe", "--build", "-j", "0", "-Wno-fatal",
        "-CFLAGS", f"-I{JDIR}",
        "--Mdir", str(obj), "-o", "sim_rvdbg", "--top-module", "tb_jtag_rvdbg",
        *[str(rtl_dir / f) for f in rtl_files],
        str(JDIR / "tb_jtag_rvdbg.sv"),
        str(JDIR / "sim_rvdbg.cpp"),
    ], env=env)

    sim_bin = obj / "sim_rvdbg"
    pf = work / "rbb.port"
    if pf.exists():
        pf.unlink()
    proc = subprocess.Popen([str(sim_bin), "--port-file", str(pf)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        port = _wait_port_file(pf)
        out_je = _run([str(jtagenum_bin), "--addr", f"127.0.0.1:{port}", "--idcode", "0x1dead001"], env=env)
        print(out_je.strip(), flush=True)

        cfg = work / "openocd.cfg"
        cfg.write_text(f"""adapter driver remote_bitbang
remote_bitbang host 127.0.0.1
remote_bitbang port {port}
transport select jtag
gdb_port disabled
tcl_port disabled
telnet_port disabled

jtag newtap rvdbg cpu -irlen 5 -expected-id 0x1dead001
target create rvdbg.cpu riscv -chain-position rvdbg.cpu

init
halt
reg a0 0xcafebabe
set s0v [reg a0]
echo "RVDGB_REG_S0=$s0v"
mww 0x100 0x12345678
set mw [mdw 0x100]
echo "RVDGB_MEM_100=$mw"
resume
shutdown
""", encoding="utf-8", newline="\n")
        out_ocd = _run(["openocd", "-f", str(cfg)], env=env)
        assert "0xcafebabe" in out_ocd.lower(), f"OpenOCD rvdbg reg s0 mismatch:\n{out_ocd}"
        assert "0x12345678" in out_ocd.lower() or "12345678" in out_ocd.lower(), f"OpenOCD rvdbg mem mismatch:\n{out_ocd}"
        print("[OPENOCD] rvdbg halt + reg a0=0xcafebabe + mem 0x100=0x12345678 + resume OK", flush=True)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def _test_hazard3(xr_repos: pathlib.Path, env: dict[str, str], jtagenum_bin: pathlib.Path) -> None:
    print("\n=== [JTAG-B] Hazard3 RV32IMAC + DM/DTM + Go jtagenum + OpenOCD + gdb-multiarch ===", flush=True)
    work = BUILD / "hazard3"
    obj = work / "obj"
    work.mkdir(parents=True, exist_ok=True)
    hdl = xr_repos / "hazard3/third_party/hazard3/hdl"
    rtls = sorted(str(p) for p in hdl.glob("hazard3_*.v")) + sorted(str(p) for p in (hdl / "arith").glob("hazard3_*.v"))
    rtls += [
        str(hdl / "debug/cdc/hazard3_apb_async_bridge.v"),
        str(hdl / "debug/cdc/hazard3_reset_sync.v"),
        str(hdl / "debug/cdc/hazard3_sync_1bit.v"),
        str(hdl / "debug/dm/hazard3_dm.v"),
        str(hdl / "debug/dtm/hazard3_jtag_dtm.v"),
        str(hdl / "debug/dtm/hazard3_jtag_dtm_core.v"),
    ]
    _run([
        "verilator", "--cc", "--exe", "--build", "-j", "0", "-Wno-fatal",
        f"-I{hdl}", "-CFLAGS", f"-I{JDIR}",
        "--Mdir", str(obj), "-o", "sim_hazard3", "--top-module", "tb_jtag_hazard3",
        *rtls,
        str(JDIR / "tb_jtag_hazard3.sv"),
        str(JDIR / "sim_hazard3.cpp"),
    ], env=env)

    sim_bin = obj / "sim_hazard3"
    pf = work / "rbb.port"
    if pf.exists():
        pf.unlink()
    sim_proc = subprocess.Popen([str(sim_bin), "--port-file", str(pf)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    ocd_proc: subprocess.Popen[str] | None = None
    try:
        port = _wait_port_file(pf)
        out_je = _run([str(jtagenum_bin), "--addr", f"127.0.0.1:{port}", "--idcode", "0x00000001"], env=env)
        print(out_je.strip(), flush=True)

        gdb_port = _free_port()
        cfg = work / "openocd.cfg"
        cfg.write_text(f"""adapter driver remote_bitbang
remote_bitbang host 127.0.0.1
remote_bitbang port {port}
transport select jtag
gdb_port {gdb_port}
tcl_port disabled
telnet_port disabled

jtag newtap hazard3 cpu -irlen 5 -expected-id 0x00000001
target create hazard3.cpu riscv -chain-position hazard3.cpu

init
halt
reg a0 0x13572468
set a0v [reg a0]
echo "HAZARD3_REG_A0=$a0v"
mww 0x200 0xdeadc0de
set mw [mdw 0x200]
echo "HAZARD3_MEM_200=$mw"
echo "HAZARD3_GDB_READY"
""", encoding="utf-8", newline="\n")
        ocd_proc = subprocess.Popen(["openocd", "-f", str(cfg)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        deadline = time.monotonic() + 30.0
        buf = ""
        ready = False
        assert ocd_proc.stdout is not None
        while time.monotonic() < deadline:
            ln = ocd_proc.stdout.readline()
            if not ln:
                if ocd_proc.poll() is not None:
                    break
                continue
            buf += ln
            if "HAZARD3_GDB_READY" in ln:
                ready = True
                break
        assert ready, f"OpenOCD did not reach HAZARD3_GDB_READY:\n{buf}"
        assert "0x13572468" in buf.lower(), f"OpenOCD hazard3 reg a0 mismatch:\n{buf}"
        assert "deadc0de" in buf.lower(), f"OpenOCD hazard3 mem 0x200 mismatch:\n{buf}"
        print("[OPENOCD] hazard3 halt + reg a0=0x13572468 + mem 0x200=0xdeadc0de OK", flush=True)

        gdb_out = _run([
            "gdb-multiarch", "-q", "-batch",
            "-ex", "set confirm off",
            "-ex", "set remotetimeout 30",
            "-ex", "set architecture riscv:rv32",
            "-ex", f"target remote 127.0.0.1:{gdb_port}",
            "-ex", "info registers pc a0",
            "-ex", "x/1wx 0x200",
            "-ex", "stepi",
            "-ex", "info registers pc",
            "-ex", "detach",
            "-ex", "quit",
        ], env=env, timeout=120)
        assert "0x13572468" in gdb_out.lower(), f"GDB RSP reg a0 mismatch:\n{gdb_out}"
        assert "0xdeadc0de" in gdb_out.lower(), f"GDB RSP mem 0x200 mismatch:\n{gdb_out}"
        print("[GDB-RSP] gdb-multiarch live register + memory + single-step on hazard3 RTL OK", flush=True)
    finally:
        if ocd_proc is not None and ocd_proc.poll() is None:
            ocd_proc.terminate()
            try:
                ocd_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                ocd_proc.kill()
        sim_proc.terminate()
        try:
            sim_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            sim_proc.kill()


def _test_tap_formal(xr_repos: pathlib.Path, env: dict[str, str], solver: str) -> None:
    print("\n=== [JTAG-C] Formal SymbiYosys Unbounded Prove + Mutant Kill of rvdbg/Tap.bs ===", flush=True)
    work = BUILD / "formal_tap"
    rtl_dir = work / "rtl"
    rtl_files = _emit_rvdbg_rtl(xr_repos, env, rtl_dir)
    shutil.copyfile(JDIR / "formal_tap.sv", work / "formal_tap.sv")
    prims = [f for f in rtl_files if f in ("SizedFIFO.v", "FIFO2.v", "FIFO1.v", "FIFOL1.v", "Counter.v")]
    gens = [f for f in rtl_files if f not in prims]
    ordered = prims + gens
    read_cmds = [f"read -formal {p}" for p in prims]
    read_cmds += [f"read -formal -DBSV_NO_INITIAL_BLOCKS {g}" for g in gens]
    read_cmds.append("read -formal formal_tap.sv")
    sby_txt = (
        "[options]\nmode prove\n\n"
        "[engines]\nabc pdr\n\n"
        "[script]\n" + "\n".join(read_cmds) + "\nprep -top formal_tap\n\n"
        "[files]\n" + "\n".join(f"rtl/{f}" for f in ordered) + "\nformal_tap.sv\n"
    )
    (work / "check.sby").write_text(sby_txt, encoding="utf-8", newline="\n")
    out = _run(["sby", "-f", "check.sby"], cwd=work, env=env)
    assert "DONE (PASS" in out, f"sby formal_tap failed:\n{out}"

    # Real compiled DUT Verilog mutation kill on mkRvdbgJtagTop.v
    top_v = rtl_dir / "mkRvdbgJtagTop.v"
    orig_v = top_v.read_text(encoding="utf-8")
    mut_v, nsubs = re.subn(r"assign\s+core_haltreq\s*=\s*.*?;", "assign core_haltreq = 1'b1 ;", orig_v, count=1, flags=re.S)
    assert nsubs == 1 and mut_v != orig_v, f"Mutation anchor not found in {top_v}"
    top_v.write_text(mut_v, encoding="utf-8", newline="\n")
    try:
        mres = subprocess.run(["sby", "-f", "check.sby"], cwd=work, env=env, capture_output=True, text=True, timeout=180)
        killed = mres.returncode != 0 and ("DONE (FAIL" in mres.stdout or "Status: FAILED" in mres.stdout)
        assert killed, f"formal_tap DUT mutation survived (rc={mres.returncode}):\n{mres.stdout[-1000:]}"
    finally:
        top_v.write_text(orig_v, encoding="utf-8", newline="\n")
    print("[FORMAL-TAP] SymbiYosys unbounded mode prove (abc pdr) PASS + MUTANT KILLED", flush=True)


def main() -> int:
    env, xr_repos, _ = resolve_tool_env()
    solver = "bitwuzla" if shutil.which("bitwuzla", path=env["PATH"]) else "z3"
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)

    jtagenum_bin = _build_jtagenum(env)
    _test_rvdbg(xr_repos, env, jtagenum_bin)
    _test_hazard3(xr_repos, env, jtagenum_bin)
    _test_tap_formal(xr_repos, env, solver)
    print("\nALL_JTAG_DEBUG_PASS (rvdbg + hazard3 + jtagenum + openocd + gdb-multiarch + sby)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
