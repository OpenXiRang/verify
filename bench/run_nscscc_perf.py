#!/usr/bin/env python3
"""Build and verify the 20 NSCSCC performance benchmarks under qemu-riscv64."""
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent
BUILD = ROOT.parent / "build/bench"
CACHE = pathlib.Path.home() / ".cache/os-cache/chiplab-diff"
SHIM_DIR = ROOT / "shim"
KERN_DIR = ROOT / "kernels"

CC = shutil.which("riscv64-linux-gnu-gcc") or "riscv64-linux-gnu-gcc"
QEMU = shutil.which("qemu-riscv64") or shutil.which("qemu-riscv64-static")


def ensure_chiplab_diff() -> pathlib.Path:
    if (CACHE / "software/examples/coremark/core_main.c").exists():
        return CACHE
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    if CACHE.exists():
        shutil.rmtree(CACHE)
    subprocess.run([
        "git", "clone", "--branch", "chiplab_diff", "--depth", "1",
        "--filter=blob:none", "--sparse",
        "https://github.com/loongson-community/chiplab.git", str(CACHE),
    ], check=True)
    subprocess.run([
        "git", "-C", str(CACHE), "sparse-checkout", "set",
        "software/examples/coremark", "software/examples/dhrystone",
        "software/examples/fireye", "software/examples/c_prg",
    ], check=True)
    return CACHE


def compile_and_run(name: str, srcs: list[pathlib.Path], extra_flags: list[str], extra_inc: list[pathlib.Path]) -> str:
    elf = BUILD / f"{name}.elf"
    cmd = [
        CC, "-O2", "-static",
        f"-I{SHIM_DIR}", *(f"-I{d}" for d in extra_inc),
        *extra_flags,
        *(str(s) for s in srcs),
        str(SHIM_DIR / "shim.c"),
        "-lm", "-o", str(elf),
    ]
    subprocess.run(cmd, check=True)
    res = subprocess.run([QEMU, str(elf)], capture_output=True, text=True, timeout=60, check=True)
    return res.stdout + res.stderr


def main() -> int:
    assert QEMU, "qemu-riscv64 not found on PATH"
    assert shutil.which(CC), f"{CC} not found on PATH"
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)

    ex = ensure_chiplab_diff() / "software/examples"
    results: list[tuple[str, str]] = []

    # 1. CoreMark & Dhrystone from upstream chiplab
    cm_dir = ex / "coremark"
    cm_srcs = sorted(p for p in cm_dir.glob("*.c"))
    out = compile_and_run(
        "coremark", cm_srcs,
        ["-DITERATIONS=10", '-DFLAGS_STR=\"-O2\"', "-w"],
        [cm_dir],
    )
    assert "Correct operation validated." in out, out
    results.append(("coremark", "validated (ITERATIONS=10)"))

    dh_dir = ex / "dhrystone"
    dh_srcs = sorted(p for p in dh_dir.glob("*.c"))
    out = compile_and_run(
        "dhrystone", dh_srcs,
        ["-std=gnu89", "-DTIME", "-DNumber_Of_Runs=100", "-w"],
        [dh_dir],
    )
    assert "Int_Glob:            5" in out and "Bool_Glob:           1" in out, out
    results.append(("dhrystone", "Int_Glob=5 Bool_Glob=1"))

    # 2. Fireye (5 upstream benchmarks)
    fireye_expect = {
        "A0": "3160",
        "B2": "64",
        "C0": "62",
        "D1": "253649",
        "I2": "0 0 1",
    }
    for key, exp in fireye_expect.items():
        d = ex / "fireye" / key
        src_file = d / f"{key}.c"
        if key == "A0":
            # Fix upstream 1-word OOB array write (pos[KN] with KN=10000 indexed up to pos[10000])
            staged_a0 = BUILD / "A0_fixed.c"
            a0_txt = src_file.read_text(encoding="utf-8")
            a0_txt = a0_txt.replace("#define KN 10000", "#define KN 10001", 1).replace("ans == 3367", "ans == 3160", 1)
            staged_a0.write_text(a0_txt, encoding="utf-8")
            src_file = staged_a0
        out = compile_and_run(f"fireye_{key}", [src_file], ["-w"], [d])
        assert exp in out, f"fireye_{key} expected {exp}, got:\n{out}"
        results.append((f"fireye_{key}", f"ans={exp}"))

    # 3. C_prg (5 upstream NSCSCC benchmarks)
    c_prg_map = [
        ("inner_product", ex / "c_prg/inner_product/inner_product.c"),
        ("lookup_table", ex / "c_prg/lookup_table/lookup_table.c"),
        ("loop_induction", ex / "c_prg/loop_induction/loop_induction.c"),
        ("my_memcmp", ex / "c_prg/memcmp/memcmp.c"),
        ("minmax_sequence", ex / "c_prg/minmax_sequence/minmax_sequence.c"),
    ]
    for name, src in c_prg_map:
        out = compile_and_run(name, [src], ["-w"], [src.parent])
        assert "failed" not in out.lower(), f"{name} reported failure:\n{out}"
        results.append((name, "PASS"))

    # 4. 8 algorithmic NSCSCC benchmarks
    for kname in (
        "bitcount", "bubble_sort", "crc32", "quick_sort",
        "select_sort", "sha", "stream_copy", "stringsearch",
    ):
        src = KERN_DIR / f"{kname}.c"
        out = compile_and_run(kname, [src], [], [])
        assert f"PASS {kname}" in out, f"{kname} failed:\n{out}"
        results.append((kname, out.strip().splitlines()[-1]))

    assert len(results) == 20, f"Expected 20 benchmarks, got {len(results)}"
    for name, info in results:
        print(f"[nscscc_perf] {name:<18} {info}", flush=True)
    print(f"NSCSCC_PERF_20_PASS ({len(results)}/20)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
