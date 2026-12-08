"""Assemble and link sbi_probe.bin using riscv64-linux-gnu-gcc."""
import pathlib
import subprocess

HERE = pathlib.Path(__file__).resolve().parent


def ensure_probe(build_dir: pathlib.Path) -> pathlib.Path:
    build_dir.mkdir(parents=True, exist_ok=True)
    elf = build_dir / "sbi_probe.elf"
    binf = build_dir / "sbi_probe.bin"
    subprocess.run([
        "riscv64-linux-gnu-gcc", "-march=rv64imac_zicsr", "-mabi=lp64",
        "-nostdlib", "-static", "-Wl,-T," + str(HERE / "sbi_probe.ld"),
        str(HERE / "sbi_probe.S"), "-o", str(elf),
    ], check=True)
    subprocess.run(["riscv64-linux-gnu-objcopy", "-O", "binary", str(elf), str(binf)], check=True)
    return binf
