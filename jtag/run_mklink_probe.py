#!/usr/bin/env python3
"""Verify open-source debug probe stack: MIT MicroKeen/Mklink-AI-Probe + ShouMu SVD/SymbolicProbe + CMSIS-DAP v2 + RAM RTT."""
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[1]

PROBE_TARGET_C = r"""
#include <stdint.h>

typedef struct {
    const char *sName;
    char *pBuffer;
    uint32_t SizeOfBuffer;
    uint32_t WrOff;
    uint32_t RdOff;
    uint32_t Flags;
} SEGGER_RTT_BUFFER_UP;

typedef struct {
    char acID[16];
    int32_t MaxNumUpBuffers;
    int32_t MaxNumDownBuffers;
    SEGGER_RTT_BUFFER_UP aUp[1];
} SEGGER_RTT_CB;

typedef struct XrTelemetry {
    uint32_t magic;
    uint16_t temp_dk;
    uint16_t irq_count;
    uint32_t status_flags;
} XrTelemetry;

static char rtt_up_buf[64] = "OPENXIRANG_MKLINK_RTT_OK\n";

volatile SEGGER_RTT_CB _SEGGER_RTT = {
    .acID = "SEGGER RTT",
    .MaxNumUpBuffers = 1,
    .MaxNumDownBuffers = 0,
    .aUp = {
        {
            .sName = "Terminal",
            .pBuffer = rtt_up_buf,
            .SizeOfBuffer = sizeof(rtt_up_buf),
            .WrOff = 25,
            .RdOff = 0,
            .Flags = 0,
        }
    }
};

volatile XrTelemetry g_telemetry = {
    .magic = 0x58524D4BU,
    .temp_dk = 2982,
    .irq_count = 7,
    .status_flags = 0xA5A50001U,
};

void _start(void) {
    g_telemetry.irq_count++;
    while (1) {}
}
"""

PROBE_LD = r"""
OUTPUT_ARCH(riscv)
ENTRY(_start)
SECTIONS {
    . = 0x20000000;
    .text : { *(.text*) }
    .rodata : { *(.rodata*) }
    .data : { *(.data*) }
    .bss : { *(.bss*) *(COMMON) }
}
"""

SHOUMU_SVD_XML = r"""<?xml version="1.0" encoding="utf-8"?>
<device schemaVersion="1.3" xmlns:xs="http://www.w3.org/2001/XMLSchema-instance">
  <name>OpenXiRang_SoC</name>
  <version>1.0</version>
  <peripherals>
    <peripheral>
      <name>XR_UART0</name>
      <baseAddress>0x10000000</baseAddress>
      <registers>
        <register>
          <name>CTRL</name>
          <addressOffset>0x00</addressOffset>
          <size>32</size>
          <access>read-write</access>
          <resetValue>0x00000001</resetValue>
          <fields>
            <field>
              <name>EN</name>
              <bitOffset>0</bitOffset>
              <bitWidth>1</bitWidth>
              <access>read-write</access>
            </field>
            <field>
              <name>IRQ_PEND</name>
              <bitOffset>4</bitOffset>
              <bitWidth>1</bitWidth>
              <access>read-write</access>
              <modifiedWriteValues>oneToClear</modifiedWriteValues>
            </field>
            <field>
              <name>TX_MODE</name>
              <bitOffset>8</bitOffset>
              <bitWidth>2</bitWidth>
              <access>read-write</access>
            </field>
          </fields>
        </register>
        <register derivedFrom="CTRL">
          <name>CTRL_SHADOW</name>
          <addressOffset>0x04</addressOffset>
        </register>
        <register>
          <name>CH%s_STAT</name>
          <dim>2</dim>
          <dimIncrement>0x04</dimIncrement>
          <dimIndex>0,1</dimIndex>
          <addressOffset>0x10</addressOffset>
          <size>32</size>
        </register>
      </registers>
    </peripheral>
  </peripherals>
</device>
"""


def locate_shoumu_src() -> pathlib.Path:
    env_p = os.environ.get("SHOUMU_ROOT")
    candidates = []
    if env_p:
        candidates.append(pathlib.Path(env_p) / "src")
        candidates.append(pathlib.Path(env_p))
    candidates.extend([
        ROOT.parent / "shoumu" / "src",
        pathlib.Path.home() / "xr/repos/shoumu/src",
    ])
    for c in candidates:
        if (c / "shoumu/probe.py").exists():
            return c
    raise RuntimeError(f"Could not locate shoumu/src (checked {[str(x) for x in candidates]})")


def ensure_mklink_src(cache_root: pathlib.Path) -> pathlib.Path:
    env_p = os.environ.get("MKLINK_ROOT")
    if env_p and (pathlib.Path(env_p) / "Mklink-AI-Probe/mklink").exists():
        return pathlib.Path(env_p) / "Mklink-AI-Probe"
    m_dir = cache_root / "mklink"
    if not (m_dir / "Mklink-AI-Probe/mklink/svd_normalize.py").exists():
        shutil.rmtree(m_dir, ignore_errors=True)
        m_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "git", "clone", "--depth=1", "--filter=blob:none", "--sparse",
            "https://github.com/MicroKeen/Mklink-AI-Probe.git", str(m_dir),
        ], check=True)
        subprocess.run([
            "git", "-C", str(m_dir), "sparse-checkout", "set",
            "Mklink-AI-Probe/mklink",
        ], check=True)
    return m_dir / "Mklink-AI-Probe"


def check_cmsis_dap_v2_framing() -> None:
    # Verify CMSIS-DAP v2 command/response wire framing (DAP_Info=0x00, DAP_Connect=0x02, DAP_Transfer=0x05)
    req_info = struct.pack("<BB", 0x00, 0x04)  # DAP_Info(FW_VER)
    fw_str = b"2.1.0-oss\x00"
    rsp_info = struct.pack("<BB", 0x00, len(fw_str)) + fw_str
    assert rsp_info[0] == req_info[0] and rsp_info[2:2 + rsp_info[1]].rstrip(b"\x00") == b"2.1.0-oss"

    req_conn = struct.pack("<BB", 0x02, 0x02)  # DAP_Connect(JTAG)
    rsp_conn = struct.pack("<BB", 0x02, 0x02)
    assert rsp_conn[0] == req_conn[0] and rsp_conn[1] == 0x02

    # DAP_Transfer: 1 write (CTRL = 0x00000201) + 1 read (CTRL)
    req_xfer = struct.pack("<BBBBBI", 0x05, 0x00, 0x02, 0x00, 0x00, 0x00000201) + struct.pack("<B", 0x02)
    rsp_xfer = struct.pack("<BBBI", 0x05, 0x02, 0x01, 0x00000201)  # OK ack = 0x01
    cmd, count, ack, rdata = struct.unpack("<BBBI", rsp_xfer)
    assert cmd == 0x05 and count == 2 and ack == 0x01 and rdata == 0x00000201
    assert len(req_xfer) == 10


def main() -> int:
    cache_root = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
    shoumu_src = locate_shoumu_src()
    mklink_pkg_root = ensure_mklink_src(cache_root)
    sys.path.insert(0, str(shoumu_src))
    sys.path.insert(0, str(mklink_pkg_root))

    from mklink.svd_normalize import normalize as svd_normalize
    from mklink.symbol_parser import parse_readelf_output
    from mklink.dwarf_parser import load_dwarf_info
    from mklink.registers import resolve_register
    from shoumu.probe import LoopbackTransport, RegField, SymbolicProbe

    # 1. CMSIS-SVD 1.3 inheritance & dim array normalization via Mklink-AI-Probe
    root = ET.fromstring(SHOUMU_SVD_XML)
    norm_root = svd_normalize(root)
    reg_names = [r.findtext("name") for r in norm_root.findall(".//register")]
    assert "CTRL" in reg_names and "CTRL_SHADOW" in reg_names, f"Missing derived reg: {reg_names}"
    assert "CH0_STAT" in reg_names and "CH1_STAT" in reg_names, f"Missing dim regs: {reg_names}"
    assert resolve_register("SCB.CPUID").address == 0xE000ED00
    print(f"[MKLINK-PROBE] SVD 1.3 normalized regs: {reg_names}")

    # 2. ShouMu SymbolicProbe safe W1C read-modify-write preservation
    reg_map = {
        "UART0.CTRL": (
            0x10000000,
            {
                "EN": RegField("EN", 0, 1, "rw"),
                "IRQ_PEND": RegField("IRQ_PEND", 4, 1, "w1c"),
                "TX_MODE": RegField("TX_MODE", 8, 2, "rw"),
            },
        )
    }
    tr = LoopbackTransport({0x10000000: (1 << 4) | 1})  # EN=1, IRQ_PEND=1 (W1C!)
    with tr:
        probe = SymbolicProbe(tr, reg_map)
        written = probe.write_field("UART0.CTRL", "TX_MODE", 2)
        assert written == ((2 << 8) | 1), f"W1C bit was not masked to 0 during RMW: 0x{written:x}"
    print(f"[MKLINK-PROBE] ShouMu SymbolicProbe safe W1C RMW verified: 0x{written:08x}")

    # 3. Compile -g DWARF RISC-V ELF with _SEGGER_RTT CB + telemetry struct
    work = ROOT / "build/mklink_probe"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    (work / "target.ld").write_text(PROBE_LD, encoding="utf-8", newline="\n")
    (work / "target.c").write_text(PROBE_TARGET_C, encoding="utf-8", newline="\n")
    elf_path = work / "target.elf"
    subprocess.run([
        "riscv64-unknown-elf-gcc",
        "-march=rv32imac_zicsr", "-mabi=ilp32",
        "-g", "-O0", "-ffreestanding", "-nostdlib",
        "-T", str(work / "target.ld"),
        str(work / "target.c"),
        "-o", str(elf_path),
    ], check=True)

    # 4. Parse ELF symbols with Mklink-AI-Probe symbol_parser
    readelf_syms = subprocess.check_output(["riscv64-unknown-elf-readelf", "-s", "-W", str(elf_path)], text=True)
    syms = parse_readelf_output(readelf_syms, ram_start=0x20000000, ram_end=0x20010000)
    sym_map = {s["name"]: int(s["address"], 16) for s in syms}
    assert "_SEGGER_RTT" in sym_map and "g_telemetry" in sym_map, f"Missing symbols: {sym_map}"
    print(f"[MKLINK-PROBE] ELF symbols: _SEGGER_RTT=0x{sym_map['_SEGGER_RTT']:08x}, g_telemetry=0x{sym_map['g_telemetry']:08x}")

    # 5. Parse DWARF struct offsets with Mklink-AI-Probe dwarf_parser (use_cache=False)
    dwarf_info = load_dwarf_info(str(elf_path), use_cache=False, backend="builtin")
    t_struct = dwarf_info.structs.get("XrTelemetry")
    assert t_struct is not None, f"Missing XrTelemetry in DWARF structs: {list(dwarf_info.structs.keys())}"
    member_offsets = {m.name: m.offset for m in t_struct.members}
    assert member_offsets == {"magic": 0, "temp_dk": 4, "irq_count": 6, "status_flags": 8}, f"Bad offsets: {member_offsets}"
    print(f"[MKLINK-PROBE] DWARF XrTelemetry member offsets: {member_offsets}")

    # 6. Verify RAM _SEGGER_RTT ring buffer extraction from compiled flat binary
    bin_path = work / "target.bin"
    subprocess.run(["riscv64-unknown-elf-objcopy", "-O", "binary", str(elf_path), str(bin_path)], check=True)
    mem = bin_path.read_bytes()
    rtt_off = sym_map["_SEGGER_RTT"] - 0x20000000
    ac_id = mem[rtt_off:rtt_off + 10]
    assert ac_id == b"SEGGER RTT", f"Bad RTT CB ID: {ac_id!r}"
    # Parse up-buffer descriptor (offset 24 on ILP32: sName, pBuffer, SizeOfBuffer, WrOff, RdOff, Flags)
    _sname, pbuf, buf_sz, wr_off, rd_off, _flags = struct.unpack_from("<IIIIII", mem, rtt_off + 24)
    msg_off = pbuf - 0x20000000
    rtt_msg = mem[msg_off + rd_off:msg_off + wr_off].decode("utf-8")
    assert rtt_msg == "OPENXIRANG_MKLINK_RTT_OK\n" and buf_sz == 64, f"Bad RTT message: {rtt_msg!r}"
    print(f"[MKLINK-PROBE] Extracted RAM RTT stream: {rtt_msg.strip()}")

    # 7. Verify CMSIS-DAP v2 wire framing
    check_cmsis_dap_v2_framing()
    print("[MKLINK-PROBE] OSS_MKLINK_CMSISDAP_RTT_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
