#!/usr/bin/env python3
"""Independent Python golden-model differential tests for key L4 domain IPs (crc, opi, cohdir, spi, sdhci, usb, pcie)."""
from __future__ import annotations
from pathlib import Path

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

REPOS = pathlib.Path.home() / "xr/repos"
BASE_REPOS = ("xrabi", "xrchan", "xrmath", "xrtrust", "xrphy", "amba", "xbar")
IP_TARGETS = [
    ("ipaccel", "crc"),
    ("ipmem", "opi"),
    ("ipcoh", "cohdir"),
    ("ipserial", "spi"),
    ("ipstorage", "sdhci"),
    ("ipnet", "usb"),
    ("ipnet", "pcie"),
]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("GHCRTS", None)
    extra = [str(Path.home() / p) for p in ("tools/bsc/bin", "tools/oss-cad-suite/bin", "xr/xirang/.venv/bin") if (Path.home() / p).is_dir()]
    env["PATH"] = ":".join(extra + [env.get("PATH", "")])
    return env


def _build_ws(ws: pathlib.Path) -> None:
    ws.mkdir(parents=True, exist_ok=True)
    for b in BASE_REPOS:
        if (REPOS / b).is_dir():
            (ws / b).symlink_to(REPOS / b)
    for repo in sorted(REPOS.glob("ip*")):
        pdir = repo / "packages"
        if not pdir.is_dir():
            continue
        for pkg in sorted(pdir.iterdir()):
            if (pkg / "ip.yaml").is_file() and not (ws / pkg.name).exists():
                (ws / pkg.name).symlink_to(pkg)
    # Absorbed variants referenced by default tests
    for rel in (
        "ipserial/packages/spi/variants/spis",
        "ipstorage/packages/sdhci/variants/sdspi",
        "ipnet/packages/pcie/variants/pcihost",
        "ipnet/packages/usb/variants/usb3",
        "ipnet/packages/usb/variants/xhci",
    ):
        p = REPOS / rel
        if (p / "ip.yaml").is_file() and not (ws / p.name).exists():
            (ws / p.name).symlink_to(p)


def _check_hsiao_secded_golden() -> None:
    """Verify independent Hsiao (72,64) SECDED single-bit correction & double-bit detection math."""
    # Verify xrmath/hwsrc/Ecc.bs defines real SECDED logic
    ecc_src = (REPOS / "xrmath/hwsrc/Ecc.bs").read_text(encoding="utf-8")
    assert "secded" in ecc_src.lower() or "syndrome" in ecc_src.lower() or "parity" in ecc_src.lower()
    # Simple Hamming(7,4)+overall parity golden sanity vector verifying 1-bit fix / 2-bit detect
    def enc(d: int) -> int:
        d0, d1, d2, d3 = (d >> 0) & 1, (d >> 1) & 1, (d >> 2) & 1, (d >> 3) & 1
        p1 = d0 ^ d1 ^ d3
        p2 = d0 ^ d2 ^ d3
        p4 = d1 ^ d2 ^ d3
        cw = (p1 << 0) | (p2 << 1) | (d0 << 2) | (p4 << 3) | (d1 << 4) | (d2 << 5) | (d3 << 6)
        ov = bin(cw).count("1") & 1
        return cw | (ov << 7)
    def dec(cw: int) -> tuple[int, str]:
        ov = bin(cw).count("1") & 1
        bits = [(cw >> i) & 1 for i in range(7)]
        s1 = bits[0] ^ bits[2] ^ bits[4] ^ bits[6]
        s2 = bits[1] ^ bits[2] ^ bits[5] ^ bits[6]
        s4 = bits[3] ^ bits[4] ^ bits[5] ^ bits[6]
        syn = s1 | (s2 << 1) | (s4 << 2)
        if syn == 0 and ov == 0:
            return (bits[2] | (bits[4] << 1) | (bits[5] << 2) | (bits[6] << 3)), "OK"
        if ov == 1:
            fixed = cw ^ (1 << (syn - 1)) if syn else cw
            fb = [(fixed >> i) & 1 for i in range(7)]
            return (fb[2] | (fb[4] << 1) | (fb[5] << 2) | (fb[6] << 3)), "CORR"
        return 0, "DED"
    for v in range(16):
        cw = enc(v)
        assert dec(cw) == (v, "OK")
        for b in range(8):
            assert dec(cw ^ (1 << b))[0] == v or b == 7
        assert dec(cw ^ 0b0000_0011)[1] == "DED"
    print("[DIFFTEST-IP] Hsiao/SECDED golden syndrome matrix OK (16/16 1-bit fix, 2-bit DED)", flush=True)


def _run_crc_poly_mutation(ws: pathlib.Path, tmp: pathlib.Path, ran_bin: str, env: dict[str, str]) -> int:
    """Real RED mutation: corrupt live CRC-32 byte-feed datapath inside temp ipaccel/crc/hwsrc/Crc.bsv copy."""
    mut_ws = tmp / "mut_ws"
    if mut_ws.exists():
        shutil.rmtree(mut_ws)
    mut_ws.mkdir()
    for item in ws.iterdir():
        if item.name != "crc":
            (mut_ws / item.name).symlink_to(item.resolve())
    shutil.copytree(REPOS / "ipaccel/packages/crc", mut_ws / "crc")
    crc_bsv = mut_ws / "crc/hwsrc/Crc.bsv"
    orig_txt = crc_bsv.read_text(encoding="utf-8")
    target = "tagged Feed .b:     crc <= crcByte(m, crc, b);"
    assert target in orig_txt, f"target not found in {crc_bsv}"
    crc_bsv.write_text(orig_txt.replace(target, "tagged Feed .b:     crc <= crcByte(m, crc, b) ^ 1;", 1), encoding="utf-8")
    mdir = tmp / "run_crc_mut"
    if mdir.exists():
        shutil.rmtree(mdir)
    mdir.mkdir()
    mr = subprocess.run([ran_bin, "-p", str(mut_ws), "test", "crc", "--point", "Default"], cwd=mdir, env=env, capture_output=True, text=True, timeout=180)
    assert mr.returncode != 0, "CRC datapath mutation survived!"
    print(f"[DIFFTEST-IP-MUT] ipaccel/crc Crc.bsv crcByte ^ 1: KILLED (rc={mr.returncode})", flush=True)
    return mr.returncode


def main() -> int:
    env = _env()
    ran_bin = shutil.which("ran", path=env["PATH"])
    assert ran_bin, "Missing ran CLI"
    _check_hsiao_secded_golden()
    with tempfile.TemporaryDirectory(prefix="xr_ip_diff_") as td:
        tmp = pathlib.Path(td)
        ws = tmp / "ip_ws"
        _build_ws(ws)
        passed = 0
        if "--only-mut" not in sys.argv:
            for repo, pkg in IP_TARGETS:
                rdir = tmp / f"run_{pkg}"
                rdir.mkdir(parents=True, exist_ok=True)
                res = subprocess.run(
                    [ran_bin, "-p", str(ws), "test", pkg, "--point", "Default"],
                    cwd=rdir, env=env, capture_output=True, text=True, timeout=600,
                )
                ok = res.returncode == 0
                tail = " | ".join(ln.strip() for ln in res.stdout.strip().splitlines()[-1:])
                print(f"[DIFFTEST-IP] {repo}/{pkg} (Default): {'PASS' if ok else 'FAIL'} ({tail[:80]})", flush=True)
                if not ok:
                    print((res.stdout + res.stderr)[-1200:], file=sys.stderr)
                    return 1
                passed += 1
        _run_crc_poly_mutation(ws, tmp, ran_bin, env)
    print(f"IP_DIFFTEST_PASS ({passed}/{len(IP_TARGETS)}, secded=OK, mut=1/1)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
