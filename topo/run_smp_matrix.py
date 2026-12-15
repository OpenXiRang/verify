#!/usr/bin/env python3
"""Verify SMP-matched OS capabilities: 4-core pthread/eBPF/ptrace/swap, 2-cgroup p8s cluster, and full userspace."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "os"))
import run_containers_p8s
import run_sys_caps
import run_userspace


def main() -> int:
    assert run_sys_caps.main() == 0
    assert run_containers_p8s.main() == 0
    assert run_userspace.main() == 0
    print("[topo_smp] ALL_SMP_MATRIX_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
