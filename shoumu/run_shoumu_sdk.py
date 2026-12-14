#!/usr/bin/env python3
"""Live ShouMu (smu) multi-language SDK & real soc-mcu RTL co-simulation gate."""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET


REPO_ORDER = (
    "xrabi", "xrchan", "xbar", "amba", "xrsubsys", "xrtrust", "xrphy", "xrmath",
    "rvcore", "ipmem", "ipirq", "iptimer", "ipsys", "ipserial",
)


def _find_xirang_root() -> pathlib.Path:
    for cand in (
        pathlib.Path(os.environ.get("XIRANG_ROOT", "")),
        pathlib.Path.home() / "xr/xirang",
        pathlib.Path("/tmp/xr/xirang"),
    ):
        if cand and (cand / "packages/xirang/src/xirang/cli.py").is_file():
            return cand
    raise SystemExit("Cannot locate OpenXiRang/xirang checkout (set XIRANG_ROOT)")


def _find_repos_root() -> pathlib.Path:
    for cand in (
        pathlib.Path(os.environ.get("XR_REPOS_ROOT", "")),
        pathlib.Path.home() / "xr/repos",
        pathlib.Path("/tmp/xr/repos"),
    ):
        if cand and (cand / "examples/soc/mcu/ip.yaml").is_file():
            return cand
    raise SystemExit("Cannot locate OpenXiRang repos checkout (set XR_REPOS_ROOT)")


def _mount_ws(repos_root: pathlib.Path, ws: pathlib.Path) -> list[pathlib.Path]:
    ws.mkdir(parents=True, exist_ok=True)
    bsc_dirs: list[pathlib.Path] = []
    for name in REPO_ORDER:
        d = repos_root / name
        if not d.is_dir():
            raise SystemExit(f"Missing dependency repo: {d}")
        if (d / "packages").is_dir():
            for sub in sorted((d / "packages").iterdir()):
                if (sub / "ip.yaml").is_file():
                    dst = ws / sub.name
                    if not dst.exists():
                        dst.symlink_to(sub)
                    if (sub / "hwsrc").is_dir():
                        bsc_dirs.append(sub / "hwsrc")
        if (d / "ip.yaml").is_file():
            dst = ws / name
            if not dst.exists():
                dst.symlink_to(d)
        if (d / "hwsrc").is_dir():
            bsc_dirs.append(d / "hwsrc")
    mcu = repos_root / "examples/soc/mcu"
    (ws / "soc-mcu").symlink_to(mcu)
    return bsc_dirs


def _run(cmd: list[str], cwd: pathlib.Path | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=cwd, env=env, check=True, text=True, capture_output=True)


def main() -> int:
    xirang_root = _find_xirang_root()
    repos_root = _find_repos_root()
    pypath = ":".join(str(p) for p in sorted((xirang_root / "packages").glob("*/src")))
    env = dict(os.environ)
    env["PYTHONPATH"] = f"{pypath}:{env['PYTHONPATH']}" if env.get("PYTHONPATH") else pypath

    with tempfile.TemporaryDirectory(prefix="shoumu_gate_") as td:
        tmp = pathlib.Path(td)
        ws = tmp / "ws"
        bsc_dirs = _mount_ws(repos_root, ws)

        # 1. Inspect & unpack ShouMu bundle for soc-mcu via smu CLI
        _run([sys.executable, "-m", "xirang.smu", "-p", str(ws), "info", "soc-mcu"], env=env)
        unpack = tmp / "unpack"
        _run([sys.executable, "-m", "xirang.smu", "-p", str(ws), "unpack", "soc-mcu", "-o", str(unpack)], env=env)
        bsp = unpack / "soc_mcu_bsp"
        required = [
            "manifest.json", "include/soc.h", "include/soc_irqs.h",
            "include/uart.h", "include/gpio.h", "include/aclint.h",
            "svd/soc.svd", "dts/soc.dts", "ld/soc.ld",
            "rust/Cargo.toml", "rust/build.rs", "rust/src/lib.rs",
            "zig/build.zig", "zig/src/root.zig", "linux/soc_defconfig",
        ]
        for rel in required:
            assert (bsp / rel).is_file(), f"Missing ShouMu artifact: {rel}"

        # 1b. Verify 16-backend smu CLI (backends, --all export, SVD->tock-registers convert, Zig/DTC)
        bk_out = _run([sys.executable, "-m", "xirang.smu", "backends"], env=env).stdout
        for req_b in ("tock-registers", "svd2rust", "register", "bounded_registers", "bitflags", "bytemuck",
                      "c-macros", "c-struct", "cpp-constexpr", "zig-mmio", "microzig-regz",
                      "svd", "dts", "zephyr-dts", "u-boot", "json-ir"):
            assert req_b in bk_out, f"Missing ShouMu backend in smu backends: {req_b}"
        all_dir = tmp / "all_backends"
        _run([sys.executable, "-m", "xirang.smu", "-p", str(ws), "export", "soc-mcu", "--all", "-o", str(all_dir)], env=env)
        assert len(list(all_dir.iterdir())) >= 16, "Expected >=16 backend files from --all"
        _run(["zig", "ast-check", str(all_dir / "soc_mcu_zig_mmio.zig")], env=env)
        _run(["zig", "ast-check", str(all_dir / "soc_mcu_microzig_regz.zig")], env=env)
        _run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", str(tmp / "soc_all.dtb"), str(all_dir / "soc_mcu_dts.dts")], env=env)
        conv_rs = tmp / "roundtrip_tock.rs"
        _run([sys.executable, "-m", "xirang.smu", "convert", str(all_dir / "soc_mcu_svd.svd"), "--from", "svd", "-b", "tock-registers", "-o", str(conv_rs)], env=env)
        assert "register_bitfields!" in conv_rs.read_text(encoding="utf-8")

        # 2. DTS -> DTB compilation
        dtb = tmp / "soc.dtb"
        _run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", str(dtb), str(bsp / "dts/soc.dts")], env=env)
        assert dtb.stat().st_size > 64

        # 3. SVD XML + Cross-format consistency (SVD vs soc.h vs root.zig)
        soc_h = (bsp / "include/soc.h").read_text(encoding="utf-8")
        zig_root = (bsp / "zig/src/root.zig").read_text(encoding="utf-8")
        c_bases = {m.group(1).lower(): int(m.group(2), 16)
                   for m in re.finditer(r"#define\s+([A-Z0-9_]+)_BASE\s+0x([0-9a-fA-F]+)u", soc_h)}
        z_bases = {m.group(1).lower(): int(m.group(2), 16)
                   for m in re.finditer(r"pub const ([a-z0-9_]+)_base: usize = 0x([0-9a-fA-F]+);", zig_root)}
        svd_root = ET.fromstring((bsp / "svd/soc.svd").read_text(encoding="utf-8"))
        svd_bases = {}
        for periph in svd_root.findall("./peripherals/peripheral"):
            pname = (periph.findtext("name") or "").strip().lower()
            paddr = int((periph.findtext("baseAddress") or "0").strip(), 0)
            svd_bases[pname] = paddr
            if pname in c_bases:
                assert c_bases[pname] == paddr, f"SVD vs C mismatch for {pname}: {paddr:#x} vs {c_bases[pname]:#x}"
            if pname in z_bases:
                assert z_bases[pname] == paddr, f"SVD vs Zig mismatch for {pname}: {paddr:#x} vs {z_bases[pname]:#x}"
        assert svd_bases, "No peripherals found in soc.svd"
        assert "plat" not in c_bases, "Phantom PLAT_BASE should be flattened away"
        assert c_bases["plat_clint0"] == 0x02000000
        assert c_bases["plat_gpio0"] == 0x02010000
        assert c_bases["plat_uart0"] == 0x02020000
        assert c_bases["plat_timer0"] == 0x02030000
        print(f"SVD/C/Zig cross-check OK: {len(svd_bases)} peripherals matched")

        # 4. Zig compile & test against generated root.zig
        zig_test = bsp / "zig/src/verify_test.zig"
        zig_test.write_text(
            'const std = @import("std");\n'
            'const soc = @import("root.zig");\n'
            'test "shoumu addresses" {\n'
            '    try std.testing.expectEqual(@as(usize, 0x80000000), soc.mem_base);\n'
            '    try std.testing.expectEqual(@as(usize, 0x02000000), soc.plat_clint0_base);\n'
            '    try std.testing.expectEqual(@as(usize, 0x02020000), soc.plat_uart0_base);\n'
            '    try std.testing.expectEqual(@as(usize, 0x10001100), soc.uart1_base);\n'
            '}\n',
            encoding="utf-8",
        )
        _run(["zig", "test", str(zig_test)], cwd=bsp / "zig", env=env)

        # 5. Rust #![no_std] check crate generated from SVD base addresses
        rs_probe = tmp / "shoumu_probe.rs"
        rs_consts = "\n".join(
            f"pub const {k.upper()}_BASE: usize = {v:#010x};"
            for k, v in sorted(svd_bases.items())
        )
        rs_probe.write_text(
            "#![no_std]\n"
            f"{rs_consts}\n"
            "pub fn check_uart_offset() -> usize { PLAT_UART0_BASE }\n",
            encoding="utf-8",
        )
        _run(["rustc", "--edition", "2024", "--crate-type", "lib", "-D", "warnings",
              str(rs_probe), "-o", str(tmp / "libshoumu_probe.rlib")], env=env)

        # 6. C firmware (-Wall -Werror) using ShouMu headers + real soc-mcu Bluesim RTL
        fw_dir = tmp / "fw"
        fw_dir.mkdir()
        (fw_dir / "fw.ld").write_text(
            'OUTPUT_ARCH("riscv")\nENTRY(_start)\n'
            'SECTIONS {\n'
            '  . = 0x80000000;\n'
            '  .text.init : { *(.text.init) }\n'
            '  .text : { *(.text*) }\n'
            '  .rodata : { *(.rodata*) }\n'
            '  .data : { *(.data*) }\n'
            '  .bss : { *(.bss*) *(COMMON) }\n'
            '}\n',
            encoding="utf-8",
        )
        (fw_dir / "start.S").write_text(
            ".section .text.init\n.globl _start\n_start:\n"
            "  li sp, 0x800003C0\n"
            "  call main\n"
            "1:\n  j 1b\n",
            encoding="utf-8",
        )
        (fw_dir / "app.c").write_text(
            '#include "soc.h"\n'
            '#include "soc_irqs.h"\n'
            '#include "uart.h"\n'
            '#include "gpio.h"\n'
            '#include "aclint.h"\n'
            "int main(void) {\n"
            "    REG32(PLAT_UART0_BASE, UART_DIV) = 0x1A5u;\n"
            "    uint32_t uart_rb = REG32(PLAT_UART0_BASE, UART_DIV);\n"
            "    REG32(PLAT_CLINT0_BASE, 0x4000u) = 0x123u;\n"
            "    uint32_t clint_rb = REG32(PLAT_CLINT0_BASE, 0x4000u);\n"
            "    REG32(MEM_BASE, 0x3E0u) = 0x534D5521u;\n"
            "    REG32(MEM_BASE, 0x3E4u) = uart_rb;\n"
            "    REG32(MEM_BASE, 0x3E8u) = clint_rb;\n"
            "    return 0;\n"
            "}\n",
            encoding="utf-8",
        )
        _run([
            "riscv64-unknown-elf-gcc", "-march=rv32i", "-mabi=ilp32", "-Os",
            "-ffreestanding", "-nostdlib", "-Wall", "-Werror",
            f"-I{bsp / 'include'}", "-T", str(fw_dir / "fw.ld"),
            str(fw_dir / "start.S"), str(fw_dir / "app.c"),
            "-lgcc", "-o", str(fw_dir / "fw.elf"),
        ], env=env)
        _run(["riscv64-unknown-elf-objcopy", "-O", "binary", str(fw_dir / "fw.elf"), str(fw_dir / "fw.bin")], env=env)
        raw = (fw_dir / "fw.bin").read_bytes()
        assert len(raw) <= 0x3C0, f"Firmware too large for 1KB soc-mcu SRAM: {len(raw)} bytes"
        raw += b"\x00" * ((-len(raw)) % 4)
        words = [int.from_bytes(raw[i:i+4], "little") for i in range(0, len(raw), 4)]
        print(f"ShouMu C firmware compiled cleanly: {len(words)} RV32I words ({len(raw)} bytes)")

        # Assemble soc-mcu BSV via xirang
        soc_out = tmp / "soc_gen"
        _run([sys.executable, "-m", "xirang.cli", "-p", str(ws), "test", "soc-mcu", "--point", "Default", "-o", str(soc_out)], env=env)

        # Generate SocProg.bsv & SocTb.bsv from compiled C firmware + soc-mcu tbskel
        tb_dir = tmp / "tb"
        tb_dir.mkdir()
        rom = "\n".join(f"      {i}: return 32'h{w:08X};" for i, w in enumerate(words))
        expect = [(0x3E0, 0x534D5521), (0x3E4, 0x1A5), (0x3E8, 0x123)]
        chk = "\n".join(f"      {i}: return tuple2(32'h{0x80000000 + a:08X}, 32'h{v:08X});" for i, (a, v) in enumerate(expect))
        (tb_dir / "SocProg.bsv").write_text(f"""package SocProg;
Integer progLen = {len(words)};
Integer chkLen  = {len(expect)};
function Bit#(32) progWord(Bit#(32) i);
  case (i)
{rom}
    default: return 32'h00000013;
  endcase
endfunction
function Tuple2#(Bit#(32), Bit#(32)) checkAt(Bit#(32) i);
  case (i)
{chk}
    default: return tuple2(0, 0);
  endcase
endfunction
endpackage
""", encoding="utf-8")

        (tb_dir / "SocTb.bsv").write_text("""package SocTb;
import Apb4::*;
import Hart::*;
import Uart::*;
import Aclint::*;
import GpioGen::*;
import Timer::*;
import Pwm::*;
import Wdt::*;
import Spi::*;
import I2c::*;
import Pinmux::*;
import SocMcuPkg::*;
import SocProg::*;

typedef enum { Load, Run, Read, Done } Phase deriving (Bits, Eq);

(* synthesize *)
module mkSocTb(Empty);
  SocMcuIfc soc <- mkSocMcu;
  Reg#(Phase)    ph    <- mkReg(Load);
  Reg#(Bit#(32)) idx   <- mkReg(0);
  Reg#(Bit#(2))  st    <- mkReg(0);
  Reg#(Bit#(32)) wait_ <- mkReg(0);
  Reg#(Bool)     bad   <- mkReg(False);
  Reg#(Bit#(2))  tick  <- mkReg(0);

  Bool loading = ph == Load;
  Bool reading = ph == Read;
  Bool active  = loading || reading;
  Bit#(32) addr = loading ? (32'h8000_0000 + (idx << 2)) : tpl_1(checkAt(idx));
  Bit#(32) wdat = progWord(idx);

  rule drive;
    soc.bus.req(addr, 3'b000, active, active && st == 1, loading, wdat, 4'hF);
    soc.cpu_pins.halt(ph == Load);
    soc.cpu_pins.hartid(1);
    soc.plat_clint0_pins.tick(tick[0]);
    soc.plat_uart0_pins.rxd(1);
    soc.plat_uart0_pins.cts(1);
    soc.uart1_pins.rxd(1);
    soc.uart1_pins.cts(1);
    soc.plat_gpio0_pins.pin_in(0);
    soc.gpiob_pins.pin_in(0);
    soc.plat_timer0_pins.capt(0);
    soc.pwm0_pins.fault_in(0);
    soc.pwm0_pins.cap_in(0);
    soc.spi0_pins.io_i(0);
    soc.i2c0_pins.scl_in(1);
    soc.i2c0_pins.sda_in(1);
    soc.pinmux0_pins_if.func_o(0);
    soc.pinmux0_pins_if.func_oe(0);
    soc.pinmux0_pins_if.pad_i(0);
  endrule

  rule ticking; tick <= tick + 1; endrule

  rule step;
    case (ph)
      Load: begin
        if (st == 0) st <= 1;
        else if (soc.bus.pready) begin
          st <= 0;
          if (idx + 1 == fromInteger(progLen)) begin ph <= Run; idx <= 0; wait_ <= 0; end
          else idx <= idx + 1;
        end
      end
      Run: begin
        if (wait_ > 6000) begin ph <= Read; idx <= 0; st <= 0; end
        else wait_ <= wait_ + 1;
      end
      Read: begin
        if (st == 0) st <= 1;
        else if (soc.bus.pready) begin
          st <= 0;
          Bit#(32) want = tpl_2(checkAt(idx));
          if (soc.bus.prdata != want) begin
            $display("FAIL check %0d at %08h: got %08h want %08h", idx, addr, soc.bus.prdata, want);
            bad <= True;
          end
          if (idx + 1 == fromInteger(chkLen)) ph <= Done;
          else idx <= idx + 1;
        end
      end
      Done: begin
        if (bad) $display("SHOUMU_SOC_RUNTIME_FAIL");
        else $display("SHOUMU_SOC_RUNTIME_PASS checks=%0d", chkLen);
        $finish(bad ? 1 : 0);
      end
    endcase
  endrule
endmodule
endpackage
""", encoding="utf-8")

        bdir = tmp / "bsc_out"
        bdir.mkdir()
        search_dirs = [str(tb_dir), str(soc_out / "hwsrc")]
        if (soc_out / "Default/hwsrc").is_dir():
            search_dirs.append(str(soc_out / "Default/hwsrc"))
        search_dirs.extend(str(d) for d in bsc_dirs)
        bpath = ":".join(search_dirs) + ":+"

        _run(["bsc", "-sim", "-u", "-bdir", str(bdir), "-simdir", str(bdir), "-p", bpath, "-g", "mkSocTb", str(tb_dir / "SocTb.bsv")], env=env)
        sim_exe = bdir / "sim"
        _run(["bsc", "-sim", "-bdir", str(bdir), "-simdir", str(bdir), "-p", bpath, "-e", "mkSocTb", "-o", str(sim_exe)], env=env)
        sim_res = _run([str(sim_exe)], env=env)
        print(sim_res.stdout.strip())
        assert "SHOUMU_SOC_RUNTIME_PASS" in sim_res.stdout
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
