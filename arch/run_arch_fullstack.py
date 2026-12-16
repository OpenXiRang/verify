#!/usr/bin/env python3
"""Run industrial EVM + Keccak-256 + TCP HTTP/1.1 + JSON-RPC full-stack workload on rv64/la64/aa64/xx64/mp64."""
import argparse
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "apps/evm_http_suite.c"
BUILD = ROOT / "build/arch_fullstack"

REQUIRED_TOKENS = (
    "KECCAK256_VECTORS_PASS",
    "EVM_ERC20_DEPLOY_TRANSFER_REVERT_PASS",
    "HTTP_JSONRPC_EVM_PASS",
    "EVM_HTTP_FULLSTACK_PASS",
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arch", required=True, choices=("rv64", "la64", "aa64", "xx64", "mp64"))
    args = ap.parse_args()

    BUILD.mkdir(parents=True, exist_ok=True)
    out_bin = BUILD / f"evm_http_{args.arch}"

    if args.arch == "xx64":
        cc_cmd = ["gcc", "-O2", "-pthread", str(SRC), "-o", str(out_bin)]
        run_cmd = [str(out_bin)]
    elif args.arch == "rv64":
        cc_cmd = ["riscv64-linux-gnu-gcc", "-O2", "-static", "-pthread", str(SRC), "-o", str(out_bin)]
        run_cmd = ["qemu-riscv64", str(out_bin)]
    elif args.arch == "la64":
        cc_cmd = ["loongarch64-linux-gnu-gcc", "-O2", "-static", "-pthread", str(SRC), "-o", str(out_bin)]
        run_cmd = ["qemu-loongarch64", str(out_bin)]
    elif args.arch == "aa64":
        cc_cmd = ["aarch64-linux-gnu-gcc", "-O2", "-static", "-pthread", str(SRC), "-o", str(out_bin)]
        run_cmd = ["qemu-aarch64", str(out_bin)]
    else:
        cc_cmd = [
            "clang", "--target=mips64el-linux-gnuabi64", "-O2",
            "-fno-pic", "-mno-abicalls", "-G", "0", "-ffreestanding",
            "-nostdlib", "-static", "-fuse-ld=lld", "-Wl,-e,_start",
            "-DXR_FREESTANDING_MIPS64", str(SRC), "-o", str(out_bin),
        ]
        run_cmd = ["qemu-mips64el", str(out_bin)]

    subprocess.run(cc_cmd, check=True)
    res = subprocess.run(run_cmd, capture_output=True, text=True, timeout=60, check=True)
    for tok in REQUIRED_TOKENS:
        assert tok in res.stdout, f"[{args.arch}] missing {tok!r}:\n{res.stdout}\n{res.stderr}"
    print(f"[arch_fullstack:{args.arch}] ALL_TOKENS_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
