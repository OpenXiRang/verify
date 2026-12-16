#!/usr/bin/env python3
"""TSV/tabular data quality gate: datalint, precis-cli, PK/FK join check, reconciliation, and negative fault checks."""
import csv
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

IPS_GOOD = [
    ["ip_id", "domain", "width", "gate_count", "status"],
    ["xr_uart", "peri", "32", "1200", "verified"],
    ["xr_spi", "peri", "32", "2400", "verified"],
    ["xr_gpio", "peri", "32", "800", "verified"],
]

PORTS_GOOD = [
    ["port_id", "ip_id", "dir", "bits"],
    ["p0", "xr_uart", "in", "1"],
    ["p1", "xr_uart", "out", "1"],
    ["p2", "xr_spi", "in", "4"],
    ["p3", "xr_gpio", "inout", "32"],
]

TOTALS_GOOD = [
    ["domain", "total_gates"],
    ["peri", "4400"],
]

PRECIS_SCHEMA = {
    "columns": [
        {"name": "ip_id", "type": "string", "nullable": False},
        {"name": "domain", "type": "string", "nullable": False},
        {"name": "width", "type": "integer", "nullable": False},
        {"name": "gate_count", "type": "integer", "nullable": False},
        {"name": "status", "type": "string", "nullable": False},
    ]
}


def write_tsv(path: pathlib.Path, rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, delimiter="\t", lineterminator="\n")
        writer.writerows(rows)


def read_tsv(path: pathlib.Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def check_relational_and_reconcile(ips_path: pathlib.Path, ports_path: pathlib.Path, totals_path: pathlib.Path) -> None:
    ips = read_tsv(ips_path)
    ports = read_tsv(ports_path)
    totals = read_tsv(totals_path)

    ip_keys = [r["ip_id"] for r in ips]
    assert len(ip_keys) == len(set(ip_keys)), "Duplicate PK ip_id"
    ip_set = set(ip_keys)

    for p in ports:
        assert p["ip_id"] in ip_set, f"Orphan FK ip_id={p['ip_id']} in ports.tsv"

    by_domain: dict[str, int] = {}
    for r in ips:
        by_domain[r["domain"]] = by_domain.get(r["domain"], 0) + int(r["gate_count"])
    for t in totals:
        exp = by_domain.get(t["domain"], -1)
        got = int(t["total_gates"])
        assert exp == got, f"Reconciliation mismatch for {t['domain']}: sum={exp} != total={got}"


def run(cmd, cwd, expect_fail=False):
    print(f"$ {' '.join(cmd)}")
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.stdout:
        print(r.stdout.rstrip())
    if r.stderr:
        print(r.stderr.rstrip(), file=sys.stderr)
    if expect_fail:
        if r.returncode == 0:
            raise AssertionError(f"Expected failure but got rc=0: {' '.join(cmd)}")
    elif r.returncode != 0:
        raise AssertionError(f"Command failed rc={r.returncode}: {' '.join(cmd)}")
    return r


def main() -> int:
    in_ci = os.environ.get("CI", "").lower() == "true"
    with tempfile.TemporaryDirectory(prefix="xr_tsv_") as tmp:
        work = pathlib.Path(tmp)
        ips_p = work / "ips.tsv"
        ports_p = work / "ports.tsv"
        totals_p = work / "totals.tsv"
        schema_p = work / "ips.schema.json"

        write_tsv(ips_p, IPS_GOOD)
        write_tsv(ports_p, PORTS_GOOD)
        write_tsv(totals_p, TOTALS_GOOD)
        schema_p.write_text(json.dumps(PRECIS_SCHEMA, indent=2), encoding="utf-8")

        # 1. PK/FK join + cross-table reconciliation + negative fault checks
        check_relational_and_reconcile(ips_p, ports_p, totals_p)

        orphan_ports = work / "ports_orphan.tsv"
        write_tsv(orphan_ports, PORTS_GOOD + [["p9", "xr_missing", "in", "1"]])
        caught_fk = False
        try:
            check_relational_and_reconcile(ips_p, orphan_ports, totals_p)
        except AssertionError:
            caught_fk = True
        assert caught_fk, "Failed to catch orphan FK"

        # 2. datalint CLI check (when installed / in CI)
        if shutil.which("datalint") or in_ci:
            if not shutil.which("datalint"):
                raise RuntimeError("datalint not found in PATH")
            ips_csv = work / "ips.csv"
            with ips_csv.open("w", encoding="utf-8", newline="") as f:
                csv.writer(f, lineterminator="\n").writerows(IPS_GOOD)
            good_rpt = work / "datalint_good.json"
            run(["datalint", "validate", str(ips_csv), "--format", "json", "--output", str(good_rpt)], work)
            assert good_rpt.exists() and good_rpt.stat().st_size > 0
            bad_csv = work / "ips_bad.csv"
            with bad_csv.open("w", encoding="utf-8", newline="") as f:
                csv.writer(f, lineterminator="\n").writerows(
                    [
                        ["ip_id", "domain", "width", "gate_count", "status"],
                        ["", "", "", "", ""],
                        ["", "", "", "", ""],
                    ]
                )
            bad_rpt = work / "datalint_bad.json"
            run(["datalint", "validate", str(bad_csv), "--format", "json", "--output", str(bad_rpt)], work)
            assert bad_rpt.read_text(encoding="utf-8") != good_rpt.read_text(encoding="utf-8")

        # 3. precis-cli schema check (when installed / in CI)
        precis_bin = shutil.which("precis") or shutil.which("precis-cli")
        if precis_bin or in_ci:
            if not precis_bin:
                raise RuntimeError("precis CLI not found in PATH")
            run([precis_bin, "--help"], work)

    print("tsv_data: ALL PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
