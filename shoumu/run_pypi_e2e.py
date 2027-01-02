#!/usr/bin/env python3
"""Clean-room external-user E2E installing published PyPI xirang==0.7.6 only."""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

TARGET_VERSION = "0.7.6"


def _clean_env() -> dict[str, str]:
    drop = {"PYTHONPATH", "XIRANG", "XIRANG_ROOT"}
    env = {k: v for k, v in os.environ.items() if k not in drop}
    local_bin = str(pathlib.Path.home() / ".local/bin")
    env["PATH"] = f"{local_bin}:{env.get('PATH', '')}"
    return env


def _run(args: list[str], cwd: pathlib.Path, env: dict[str, str], check: bool = True) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(args), flush=True)
    res = subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=True, check=False, timeout=180)
    if check and res.returncode != 0:
        if res.stdout:
            print(res.stdout, flush=True)
        if res.stderr:
            print(res.stderr, file=sys.stderr, flush=True)
        raise subprocess.CalledProcessError(res.returncode, args, output=res.stdout, stderr=res.stderr)
    return res


def _lsp_frame(msg: dict[str, object]) -> bytes:
    raw = json.dumps(msg).encode("utf-8")
    return f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw


def _read_lsp_msg(stream) -> dict[str, object]:
    hdr = b""
    while b"\r\n\r\n" not in hdr:
        ch = stream.read(1)
        assert ch, "xirang-lsp closed stdout unexpectedly"
        hdr += ch
    length = 0
    for line in hdr.decode("ascii", "ignore").splitlines():
        if line.lower().startswith("content-length:"):
            length = int(line.split(":", 1)[1].strip())
    return json.loads(stream.read(length).decode("utf-8"))


def main() -> int:
    env = _clean_env()
    with tempfile.TemporaryDirectory(prefix="xr_pypi_e2e_") as td:
        tmp = pathlib.Path(td)
        venv = tmp / "venv"
        uv = shutil.which("uv", path=env["PATH"])
        if uv:
            _run([uv, "venv", "--python", "3.14", str(venv)], tmp, env)
            _run([uv, "pip", "install", "--python", str(venv / "bin/python"), "--no-cache", f"xirang=={TARGET_VERSION}", "shoumu==0.6.1"], tmp, env)
        else:
            _run([sys.executable, "-m", "venv", str(venv)], tmp, env)
            _run([str(venv / "bin/pip"), "install", "--no-cache-dir", f"xirang=={TARGET_VERSION}", "shoumu==0.6.1"], tmp, env)

        vbin = venv / "bin"
        ran = str(vbin / "ran")
        xirang = str(vbin / "xirang")
        smu = str(vbin / "smu")
        lsp = str(vbin / "xirang-lsp")

        ver_ran = _run([ran, "-V"], tmp, env).stdout
        ver_xr = _run([xirang, "-V"], tmp, env).stdout
        ver_smu = _run([smu, "--version"], tmp, env).stdout
        assert TARGET_VERSION in ver_ran, ver_ran
        assert TARGET_VERSION in ver_xr, ver_xr
        assert "0.6.1" in ver_smu, ver_smu
        _run([ran, "--help"], tmp, env)
        _run([ran, "doctor", "--plugins"], tmp, env)
        assert "ip/regmap" in _run([ran, "new", "--list"], tmp, env).stdout

        ws = tmp / "ws"
        ws.mkdir()
        _run([ran, "new", "xrabi", "-t", "lib", "--dir", str(ws / "xrabi"), "--vcs", "none"], ws, env)
        _run([ran, "new", "simbehav", "-t", "target", "--dir", str(ws / "simbehav"), "--vcs", "none"], ws, env)
        pkg = ws / "extgpio"
        _run([ran, "new", "extgpio", "-t", "ip/regmap", "--dir", str(pkg), "--vcs", "none"], ws, env)
        ip_text = (pkg / "ip.yaml").read_text(encoding="utf-8")
        assert "sched:" in ip_text and "sigma:" in ip_text, ip_text

        p = ["-p", str(ws)]
        assert "extgpio" in _run([ran, *p, "list"], ws, env).stdout
        assert "extgpio" in _run([ran, *p, "show", "extgpio"], ws, env).stdout
        _run([ran, *p, "inspect", "extgpio"], pkg, env)
        _run([ran, *p, "tree", "extgpio"], pkg, env)
        _run([ran, *p, "lock", "extgpio", "-o", str(pkg / "xirang.lock")], pkg, env)
        _run([ran, *p, "lint", "extgpio"], pkg, env)
        chk_formal = _run([ran, "check", str(pkg), "--formal"], pkg, env).stdout
        assert "PASS" in chk_formal and "regs=" in chk_formal, chk_formal
        solved = tmp / "solved.json"
        _run([ran, *p, "solve", "extgpio", "--json", "-o", str(solved)], pkg, env)
        assert json.loads(solved.read_text(encoding="utf-8"))
        schema_out = _run([ran, "schema", "--pkg", str(pkg)], pkg, env).stdout
        assert "2020-12" in schema_out, schema_out[:300]
        bga_board = tmp / "bga_board.yaml"
        bga_board.write_text(
            "board: ax7203\npart: xc7a200tfbg484-2\nclocks:\n  - {name: sys_clk, port: sys_clk_p, mhz: 200.0}\n"
            "pins:\n  sys_clk_p: {pin: R4, iostandard: DIFF_SSTL15}\n  sys_clk_n: {pin: T4, iostandard: DIFF_SSTL15}\n"
            "  rst_n: {pin: T6, iostandard: LVCMOS15}\n",
            encoding="utf-8",
        )
        ip_yml = pkg / "ip.yaml"
        orig_ip = ip_yml.read_text(encoding="utf-8")
        ip_yml.write_text(orig_ip + f"\npinout:\n  from: {bga_board}\n", encoding="utf-8")
        xdc_out = _run([ran, *p, "export", "extgpio", "-f", "xdc"], pkg, env).stdout
        ip_yml.write_text(orig_ip, encoding="utf-8")
        assert "PACKAGE_PIN R4 [get_ports {sys_clk_p}]" in xdc_out and "PR4" not in xdc_out, xdc_out
        gen_dir = tmp / "gen"
        _run([ran, *p, "gen", "extgpio", "-o", str(gen_dir), "--tb"], pkg, env)
        assert any(gen_dir.iterdir())
        abi_sv = tmp / "extgpio_abi.sv"
        _run([ran, *p, "abi", "extgpio", "--lang", "sv", "-o", str(abi_sv)], pkg, env)
        assert abi_sv.is_file() and abi_sv.stat().st_size > 0

        pad_dir = tmp / "pad"
        _run([ran, "padring", "extgpio", "-o", str(pad_dir)], pkg, env)
        pad_names = {x.name for x in pad_dir.iterdir()}
        for suffix in (".sv", ".def", ".sdc", ".upf", ".bsdl", "_ballmap.csv", ".kicad_sym"):
            assert any(n.endswith(suffix) for n in pad_names), f"Missing padring output *{suffix}: {pad_names}"

        budget_html = tmp / "budget.html"
        _run([ran, "tui", "extgpio", "--html", str(budget_html)], pkg, env)
        assert "OpenXiRang" in budget_html.read_text(encoding="utf-8")

        bk_lines = [ln for ln in _run([smu, "backends"], tmp, env).stdout.splitlines() if ln.strip()]
        assert len(bk_lines) == 16

        svd = tmp / "ext_uart.svd"
        svd.write_text(
            """<?xml version="1.0" encoding="utf-8"?>
<device schemaVersion="1.3">
  <name>ExtSoc</name>
  <peripherals>
    <peripheral>
      <name>UART0</name>
      <baseAddress>0x10000000</baseAddress>
      <addressBlock><offset>0x0</offset><size>0x100</size><usage>registers</usage></addressBlock>
      <registers>
        <register><name>CTRL</name><addressOffset>0x00</addressOffset><size>32</size><access>read-write</access>
          <fields><field><name>EN</name><bitOffset>0</bitOffset><bitWidth>1</bitWidth></field></fields></register>
        <register><name>STATUS</name><addressOffset>0x04</addressOffset><size>32</size><access>read-write</access>
          <fields><field><name>TXE</name><bitOffset>0</bitOffset><bitWidth>1</bitWidth></field></fields></register>
      </registers>
    </peripheral>
  </peripherals>
</device>
""",
            encoding="utf-8",
        )
        sdk = tmp / "sdk"
        sdk.mkdir()
        for bk, fname in (
            ("tock-registers", "uart_tock.rs"),
            ("c-struct", "uart_c.h"),
            ("cpp-constexpr", "uart_cpp.hpp"),
            ("zig-mmio", "uart.zig"),
            ("dts", "ext.dts"),
        ):
            _run([smu, "convert", str(svd), "-b", bk, "--with-tests", "-o", str(sdk / fname)], tmp, env)

        c_test = sdk / "uart_c_test.c"
        if c_test.is_file() and shutil.which("gcc", path=env["PATH"]):
            _run(["gcc", "-std=c11", "-Wall", "-Wextra", "-Werror", str(c_test), "-o", str(sdk / "c_test")], sdk, env)
            _run([str(sdk / "c_test")], sdk, env)

        cpp_test = sdk / "uart_cpp_test.cpp"
        if cpp_test.is_file() and shutil.which("g++", path=env["PATH"]):
            _run(["g++", "-std=c++20", "-Wall", "-Wextra", "-Werror", str(cpp_test), "-o", str(sdk / "cpp_test")], sdk, env)
            _run([str(sdk / "cpp_test")], sdk, env)

        if shutil.which("dtc", path=env["PATH"]):
            _run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", str(sdk / "ext.dtb"), str(sdk / "ext.dts")], sdk, env)
            assert (sdk / "ext.dtb").stat().st_size > 0

        for target in ("embassy-rs", "linux-drv", "zephyr-drv", "qemu-dev", "renode-cs", "verilator-dpi"):
            td_out = tmp / f"gen_{target}"
            _run([smu, "gen", "--target", target, "--name", "ExtUart", "--with-tests", "-o", str(td_out)], tmp, env)
            assert any(x.stat().st_size > 0 for x in td_out.iterdir())

        assert "uart0.ctrl" in _run([smu, "probe", "dump"], tmp, env).stdout
        assert "0x" in _run([smu, "probe", "read", "uart0.ctrl"], tmp, env).stdout
        assert "0x00000000" in _run([smu, "probe", "write", "uart0.ctrl.en=0"], tmp, env).stdout
        assert "ber_upper_bound" in _run([smu, "probe", "ber", "--bits", "100000"], tmp, env).stdout
        assert "PASS" in _run([smu, "probe", "mbist"], tmp, env).stdout

        proc = subprocess.Popen([lsp], cwd=tmp, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdin and proc.stdout
        try:
            proc.stdin.write(_lsp_frame({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}))
            proc.stdin.flush()
            assert _read_lsp_msg(proc.stdout)["result"]["capabilities"]["hoverProvider"] is True
            proc.stdin.write(_lsp_frame({"jsonrpc": "2.0", "id": 2, "method": "textDocument/completion", "params": {}}))
            proc.stdin.flush()
            assert len(_read_lsp_msg(proc.stdout)["result"]) >= 3
            proc.stdin.write(_lsp_frame({"jsonrpc": "2.0", "id": 3, "method": "textDocument/hover", "params": {}}))
            proc.stdin.flush()
            assert "0." in _read_lsp_msg(proc.stdout)["result"]["contents"]["value"]
            proc.stdin.write(_lsp_frame({"jsonrpc": "2.0", "id": 4, "method": "shutdown"}))
            proc.stdin.flush()
            assert _read_lsp_msg(proc.stdout)["result"] is None
            proc.stdin.write(_lsp_frame({"jsonrpc": "2.0", "method": "exit"}))
            proc.stdin.flush()
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    print("[pypi_e2e] PYPI_XIRANG_0_7_6_BLACKBOX_E2E_PASS", flush=True)

    with tempfile.TemporaryDirectory(prefix="smu_pypi_e2e_") as td2:
        tmp2 = pathlib.Path(td2)
        venv2 = tmp2 / "venv"
        uv = shutil.which("uv", path=env["PATH"])
        if uv:
            _run([uv, "venv", "--python", "3.14", str(venv2)], tmp2, env)
            _run([uv, "pip", "install", "--python", str(venv2 / "bin/python"), "--no-cache", "shoumu==0.6.1"], tmp2, env)
        else:
            _run([sys.executable, "-m", "venv", str(venv2)], tmp2, env)
            _run([str(venv2 / "bin/pip"), "install", "--no-cache-dir", "shoumu==0.6.1"], tmp2, env)

        smu2 = str(venv2 / "bin" / "smu")
        assert "0.6.1" in _run([smu2, "--version"], tmp2, env).stdout
        bk2 = [ln for ln in _run([smu2, "backends"], tmp2, env).stdout.splitlines() if ln.strip()]
        assert len(bk2) == 16, f"Expected 16 shoumu backends, got {len(bk2)}"

        svd2 = tmp2 / "demo.svd"
        svd2.write_text(
            "<device><name>Demo</name><peripherals><peripheral><name>UART0</name>"
            "<baseAddress>0x10000000</baseAddress><registers><register><name>CTRL</name>"
            "<addressOffset>0x0</addressOffset><size>32</size><resetValue>0x1</resetValue>"
            "<fields><field><name>EN</name><bitOffset>0</bitOffset><bitWidth>1</bitWidth>"
            "<access>read-write</access></field></fields></register></registers>"
            "</peripheral></peripherals></device>",
            encoding="utf-8",
        )
        sdk2 = tmp2 / "sdk"
        sdk2.mkdir()
        for bk, fname in (
            ("tock-registers", "uart_tock.rs"),
            ("c-struct", "uart_c.h"),
            ("cpp-constexpr", "uart_cpp.hpp"),
            ("zig-mmio", "uart.zig"),
            ("dts", "ext.dts"),
        ):
            _run([smu2, "convert", str(svd2), "-b", bk, "--with-tests", "-o", str(sdk2 / fname)], tmp2, env)

        c_test2 = sdk2 / "uart_c_test.c"
        if c_test2.is_file() and shutil.which("gcc", path=env["PATH"]):
            _run(["gcc", "-std=c11", "-Wall", "-Wextra", "-Werror", str(c_test2), "-o", str(sdk2 / "c_test")], sdk2, env)
            _run([str(sdk2 / "c_test")], sdk2, env)
        cpp_test2 = sdk2 / "uart_cpp_test.cpp"
        if cpp_test2.is_file() and shutil.which("g++", path=env["PATH"]):
            _run(["g++", "-std=c++20", "-Wall", "-Wextra", "-Werror", str(cpp_test2), "-o", str(sdk2 / "cpp_test")], sdk2, env)
            _run([str(sdk2 / "cpp_test")], sdk2, env)
        if shutil.which("dtc", path=env["PATH"]):
            _run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", str(sdk2 / "ext.dtb"), str(sdk2 / "ext.dts")], sdk2, env)
            assert (sdk2 / "ext.dtb").stat().st_size > 0

        for target in ("embassy-rs", "linux-drv", "zephyr-drv", "qemu-dev", "renode-cs", "verilator-dpi"):
            td_out = tmp2 / f"gen_{target}"
            _run([smu2, "gen", "--target", target, "--name", "ExtUart", "--with-tests", "-o", str(td_out)], tmp2, env)
            assert any(x.stat().st_size > 0 for x in td_out.iterdir())

        assert "uart0.ctrl" in _run([smu2, "probe", "dump"], tmp2, env).stdout
        assert "0x" in _run([smu2, "probe", "read", "uart0.ctrl"], tmp2, env).stdout
        assert "0x00000000" in _run([smu2, "probe", "write", "uart0.ctrl.en=0"], tmp2, env).stdout
        assert "ber_upper_bound" in _run([smu2, "probe", "ber", "--bits", "100000"], tmp2, env).stdout
        assert "PASS" in _run([smu2, "probe", "mbist"], tmp2, env).stdout
        assert "idcode" in _run([smu2, "probe", "--help"], tmp2, env).stdout
        rbb_chk = _run([str(venv2 / "bin/python"), "-c", "from shoumu.probe import open_transport, RemoteBitbangDmiTransport; print(RemoteBitbangDmiTransport.__name__)"], tmp2, env).stdout
        assert "RemoteBitbangDmiTransport" in rbb_chk, rbb_chk

    print("[pypi_e2e] PYPI_SHOUMU_0_6_1_BLACKBOX_E2E_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
