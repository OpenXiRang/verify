#!/usr/bin/env python3
"""Instruction-by-instruction LoongArch32R Difftest: OpenXiRang/la500 & lacore vs la32-nemu."""
import os
import pathlib
import shutil
import struct
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent
REPOS = pathlib.Path.home() / "xr/repos"
NEMU_SO = pathlib.Path.home() / "tools/la32-nemu/la32r-nemu-interpreter-so"
BUILD = ROOT.parent / "build/difftest_la"


# LoongArch32R mini assembler
def r3(op17: int, rd: int, rj: int, rk: int) -> int:
    return (op17 << 15) | ((rk & 31) << 10) | ((rj & 31) << 5) | (rd & 31)


def r2_i12(op10: int, rd: int, rj: int, imm12: int) -> int:
    return (op10 << 22) | ((imm12 & 0xfff) << 10) | ((rj & 31) << 5) | (rd & 31)


def r1_i20(op7: int, rd: int, si20: int) -> int:
    return (op7 << 25) | ((si20 & 0xfffff) << 5) | (rd & 31)


def r2_i8(op17: int, rd: int, rj: int, ui5: int) -> int:
    return (op17 << 15) | ((ui5 & 31) << 10) | ((rj & 31) << 5) | (rd & 31)


def r2_i16(op6: int, rd: int, rj: int, off_insns: int) -> int:
    return (op6 << 26) | ((off_insns & 0xffff) << 10) | ((rj & 31) << 5) | (rd & 31)


def b_bl(op6: int, off_insns: int) -> int:
    imm = off_insns & 0x3ffffff
    lo16 = imm & 0xffff
    hi10 = (imm >> 16) & 0x3ff
    return (op6 << 26) | (lo16 << 10) | hi10


ADD_W = lambda d, j, k: r3(0b00000000000100000, d, j, k)
SUB_W = lambda d, j, k: r3(0b00000000000100010, d, j, k)
SLT = lambda d, j, k: r3(0b00000000000100100, d, j, k)
SLTU = lambda d, j, k: r3(0b00000000000100101, d, j, k)
AND = lambda d, j, k: r3(0b00000000000101001, d, j, k)
OR = lambda d, j, k: r3(0b00000000000101010, d, j, k)
XOR = lambda d, j, k: r3(0b00000000000101011, d, j, k)
MUL_W = lambda d, j, k: r3(0b00000000000111000, d, j, k)
SLLI_W = lambda d, j, s: r2_i8(0b00000000010000001, d, j, s)
SRLI_W = lambda d, j, s: r2_i8(0b00000000010001001, d, j, s)
SRAI_W = lambda d, j, s: r2_i8(0b00000000010010001, d, j, s)
ADDI_W = lambda d, j, i: r2_i12(0b0000001010, d, j, i)
ORI = lambda d, j, i: r2_i12(0b0000001110, d, j, i)
LD_W = lambda d, j, i: r2_i12(0b0010100010, d, j, i)
ST_W = lambda d, j, i: r2_i12(0b0010100110, d, j, i)
LU12I_W = lambda d, i: r1_i20(0b0001010, d, i)
BEQ = lambda j, d, off: r2_i16(0b010110, d, j, off)
BNE = lambda j, d, off: r2_i16(0b010111, d, j, off)
JIRL = lambda d, j, off: r2_i16(0b010011, d, j, off)
BL = lambda off: b_bl(0b010101, off)
NOP = lambda: ADDI_W(0, 0, 0)


def build_la500_program() -> tuple[bytes, int]:
    # Linked at 0x1c000000; data area at 0x1c008000 (lu12i.w r4, 0x1c008 -> 0x1c008000)
    insns = [
        LU12I_W(4, 0x1c008),       # 0: r4 = 0x1c008000 (scratch RAM)
        ADDI_W(5, 0, 0x123),       # 1: r5 = 0x123
        ADDI_W(6, 0, -45),         # 2: r6 = -45 (0xffffffd3)
        ADD_W(7, 5, 6),            # 3: r7 = 0xf6 (246)
        SUB_W(8, 5, 6),            # 4: r8 = 336
        AND(9, 5, 7),              # 5: r9
        OR(10, 5, 7),              # 6: r10
        XOR(11, 8, 9),             # 7: r11
        SLLI_W(12, 5, 3),          # 8: r12
        SRLI_W(13, 6, 4),          # 9: r13
        SRAI_W(14, 6, 4),          # 10: r14 (signed shift)
        SLT(15, 6, 5),             # 11: r15 = 1
        SLTU(16, 6, 5),            # 12: r16 = 0
        MUL_W(17, 5, 7),           # 13: r17 = 0x123 * 246
        LU12I_W(18, 0x12345),      # 14: r18 = 0x12345000
        ORI(18, 18, 0x678),        # 15: r18 = 0x12345678
        ST_W(18, 4, 0),            # 16: mem[0x1c008000] = 0x12345678
        ST_W(17, 4, 4),            # 17: mem[0x1c008004] = r17
        LD_W(19, 4, 0),            # 18: r19 = 0x12345678
        LD_W(20, 4, 4),            # 19: r20 = r17
        ADD_W(21, 0, 0),           # 20: sum = 0
        ADDI_W(22, 0, 1),          # 21: i = 1
        ADDI_W(23, 0, 10),         # 22: limit = 10
        # loop (idx 23):
        ADD_W(21, 21, 22),         # 23: sum += i
        ADDI_W(22, 22, 1),         # 24: i++
        BNE(22, 23, -2),           # 25: if i != 10 goto 23
        BEQ(21, 0, 2),             # 26: not taken
        BL(3),                     # 27: call idx 30
        ST_W(21, 4, 8),            # 28: mem[0x1c008008] = final sum
        # halt (idx 29):
        NOP(),                     # 29: halt PC
        # helper (idx 30):
        ADDI_W(21, 21, 100),       # 30: r21 += 100
        XOR(24, 21, 19),           # 31: r24 = r21 ^ r19
        JIRL(0, 1, 0),             # 32: return to idx 28
    ]
    data = b"".join(struct.pack("<I", w & 0xffffffff) for w in insns)
    halt_pc = 0x1c000000 + 29 * 4
    return data, halt_pc


def build_verilator_la500(rtl_dir: pathlib.Path, obj_dir: pathlib.Path, out_bin: pathlib.Path) -> None:
    vfiles = sorted(str(p) for p in rtl_dir.glob("*.v"))
    assert vfiles, f"No Verilog files in {rtl_dir}"
    subprocess.run([
        "verilator", "--cc", "--exe", "--build", "--trace",
        "-Wno-fatal", "-DSIMU",
        "--Mdir", str(obj_dir),
        "-I" + str(rtl_dir),
        "-I" + str(ROOT),
        "--top-module", "core_top",
        "-CFLAGS", "-fexceptions",
        "-LDFLAGS", "-ldl",
        *vfiles,
        str(ROOT / "la500_diff.cpp"),
        "-o", str(out_bin),
    ], check=True)


def build_verilator_lacore(rtl_dir: pathlib.Path, obj_dir: pathlib.Path, out_bin: pathlib.Path) -> None:
    subprocess.run([
        "verilator", "--cc", "--exe", "--build", "--public-flat-rw",
        "-Wall", "-Wno-DECLFILENAME",
        "--Mdir", str(obj_dir),
        "--top-module", "lacore_top",
        "-LDFLAGS", "-ldl",
        str(rtl_dir / "lacore_top.sv"),
        str(ROOT / "lacore_diff.cpp"),
        "-o", str(out_bin),
    ], check=True)


def run_mutation_proof(la500_rtl: pathlib.Path, prog_bin: pathlib.Path, halt_pc: int) -> None:
    mut_rtl = BUILD / "la500_mut_rtl"
    if mut_rtl.exists():
        shutil.rmtree(mut_rtl)
    shutil.copytree(la500_rtl, mut_rtl)
    alu_path = mut_rtl / "alu.v"
    alu_txt = alu_path.read_text(encoding="utf-8")
    old = "assign xor_result = alu_src1 ^ alu_src2;"
    assert old in alu_txt, "Expected xor_result line in open-la500 alu.v"
    # Inject real RTL ALU fault: replace XOR with OR
    alu_path.write_text(alu_txt.replace(old, "assign xor_result = alu_src1 | alu_src2;", 1), encoding="utf-8")

    mut_bin = BUILD / "la500_mut_sim"
    build_verilator_la500(mut_rtl, BUILD / "obj_la500_mut", mut_bin)
    vcd = BUILD / "la500_mut.vcd"
    res = subprocess.run([
        str(mut_bin), "--bin", str(prog_bin), "--nemu", str(NEMU_SO),
        "--halt-pc", f"0x{halt_pc:08x}", "--vcd", str(vcd),
    ], capture_output=True, text=True)
    assert res.returncode == 2, f"Mutation was NOT caught! rc={res.returncode}\n{res.stdout}\n{res.stderr}"
    assert "mismatch" in res.stderr, res.stderr
    assert vcd.exists(), "LightSSS snapshot VCD missing on la500 mutation"
    print(f"[Difftest-LA-Mutation] Caught injected alu.v fault: {res.stderr.strip().splitlines()[-1]}", flush=True)


def main() -> int:
    assert NEMU_SO.exists(), f"Missing {NEMU_SO}"
    assert shutil.which("verilator"), "verilator not found"
    la500_rtl = REPOS / "la500/third_party/open-la500"
    lacore_rtl = REPOS / "lacore/rtl"
    assert (la500_rtl / "mycpu_top.v").exists(), f"Missing {la500_rtl} (run submodule init)"
    assert (lacore_rtl / "lacore_top.sv").exists(), f"Missing {lacore_rtl}"

    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)

    # 1. lacore vs la32-nemu
    lacore_bin = BUILD / "lacore_diff_sim"
    build_verilator_lacore(lacore_rtl, BUILD / "obj_lacore", lacore_bin)
    subprocess.run([str(lacore_bin), "--nemu", str(NEMU_SO)], check=True)

    # 2. la500 vs la32-nemu
    prog_bytes, halt_pc = build_la500_program()
    prog_bin = BUILD / "la500_prog.bin"
    prog_bin.write_bytes(prog_bytes)

    la500_bin = BUILD / "la500_diff_sim"
    build_verilator_la500(la500_rtl, BUILD / "obj_la500", la500_bin)
    vcd_clean = BUILD / "la500_clean.vcd"
    subprocess.run([
        str(la500_bin), "--bin", str(prog_bin), "--nemu", str(NEMU_SO),
        "--halt-pc", f"0x{halt_pc:08x}", "--vcd", str(vcd_clean),
    ], check=True)
    assert not vcd_clean.exists(), "Clean la500 Difftest unexpectedly created VCD"

    # 3. Staged RTL mutation + LightSSS snapshot proof
    run_mutation_proof(la500_rtl, prog_bin, halt_pc)

    print("ALL_LOONGARCH_DIFFTEST_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
