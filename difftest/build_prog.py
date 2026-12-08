"""Compile diff_rv32im.S to ELF + hex + symbol addresses."""
import pathlib
import subprocess

HERE = pathlib.Path(__file__).resolve().parent


def build_rv32im(out_dir: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path, int, int]:
    out_dir.mkdir(parents=True, exist_ok=True)
    elf = out_dir / "diff_rv32im.elf"
    raw = out_dir / "diff_rv32im.bin"
    hexf = out_dir / "diff_rv32im.hex"
    subprocess.run([
        "riscv64-unknown-elf-gcc", "-march=rv32im", "-mabi=ilp32",
        "-static", "-mcmodel=medany", "-nostdlib", "-nostartfiles",
        "-T", str(HERE / "programs/link.ld"),
        str(HERE / "programs/diff_rv32im.S"), "-o", str(elf),
    ], check=True)
    subprocess.run(["riscv64-unknown-elf-objcopy", "-O", "binary", str(elf), str(raw)], check=True)
    syms = subprocess.run(["riscv64-unknown-elf-nm", str(elf)], check=True, capture_output=True, text=True).stdout.splitlines()
    tohost = next(int(line.split()[0], 16) for line in syms if line.endswith(" tohost"))
    halt_pc = next(int(line.split()[0], 16) for line in syms if line.endswith(" _halt"))
    b = raw.read_bytes()
    b += bytes(-len(b) % 4)
    words = [int.from_bytes(b[i:i + 4], "little") for i in range(0, len(b), 4)]
    words += [0] * (4096 - len(words))
    hexf.write_text("\n".join(f"{w:08x}" for w in words) + "\n", encoding="utf-8")
    return elf, hexf, tohost, halt_pc
