#!/usr/bin/env python3
"""Run OSCPU/yosys-sta on GCD sample and custom OpenXiRang FIFO design."""
import os
import pathlib
import shutil
import subprocess
import sys

STA_REPO = "https://github.com/OSCPU/yosys-sta.git"
ARCHIVE_BASE = "https://ysyx.oscc.cc/slides/resources/archive"
ICS55_REPO = "https://github.com/openecos-projects/icsprout55-pdk.git"
CACHE_DIR = pathlib.Path(os.environ.get("XR_YOSYS_STA_DIR", "/tmp/xr_yosys_sta"))

FIFO_V = """module xr_sync_fifo_sta (
    input        clk,
    input        rst_n,
    input        wr_en,
    input  [7:0] wr_data,
    input        rd_en,
    output [7:0] rd_data,
    output       full,
    output       empty,
    output reg [2:0] count
);
    reg [7:0] mem [0:3];
    reg [1:0] wr_ptr;
    reg [1:0] rd_ptr;

    assign full = (count == 3'd4);
    assign empty = (count == 3'd0);
    assign rd_data = mem[rd_ptr];

    wire do_wr = wr_en & ~full;
    wire do_rd = rd_en & ~empty;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_ptr <= 2'd0;
            rd_ptr <= 2'd0;
            count <= 3'd0;
        end else begin
            if (do_wr) begin
                mem[wr_ptr] <= wr_data;
                wr_ptr <= wr_ptr + 2'd1;
            end
            if (do_rd) begin
                rd_ptr <= rd_ptr + 2'd1;
            end
            if (do_wr && !do_rd)
                count <= count + 3'd1;
            else if (!do_wr && do_rd)
                count <= count - 3'd1;
        end
    end
endmodule
"""


def run(cmd, cwd, check=True):
    print(f"$ {' '.join(cmd)}")
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.stdout:
        print(r.stdout.rstrip())
    if r.stderr:
        print(r.stderr.rstrip(), file=sys.stderr)
    if check and r.returncode != 0:
        raise AssertionError(f"Command failed rc={r.returncode}: {' '.join(cmd)}")
    return r


def download_tar_bz2(url: str, dest_dir: pathlib.Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    cmd = f"curl -fsSL '{url}' | tar -xjf - -C '{dest_dir}'"
    print(f"$ {cmd}")
    r = subprocess.run(["bash", "-c", f"set -o pipefail; {cmd}"], capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError(f"Download/extract failed for {url}: {r.stderr}")


def main() -> int:
    if not shutil.which("yosys"):
        raise RuntimeError("yosys not found in PATH")
    if not (CACHE_DIR / ".git").exists():
        CACHE_DIR.parent.mkdir(parents=True, exist_ok=True)
        run(["git", "clone", "--depth=1", STA_REPO, str(CACHE_DIR)], CACHE_DIR.parent)

    bin_dir = CACHE_DIR / "bin"
    pdk_dir = CACHE_DIR / "pdk"
    if not (bin_dir / "iEDA").exists():
        download_tar_bz2(f"{ARCHIVE_BASE}/ieda.tar.bz2", bin_dir)
    if not (pdk_dir / "nangate45").exists():
        download_tar_bz2(f"{ARCHIVE_BASE}/nangate45.tar.bz2", pdk_dir)

    ics55_dir = pdk_dir / "icsprout55"
    ics55_lib = (
        ics55_dir
        / "IP/STD_cell/ics55_LLSC_H7C_V1p10C100/ics55_LLSC_H7CL/liberty/ics55_LLSC_H7CL_typ_tt_1p2_25_nldm.lib"
    )
    if not ics55_lib.exists():
        shutil.rmtree(ics55_dir, ignore_errors=True)
        for br in ["main", "ics55-v1"]:
            r = run(["git", "clone", "--depth=1", "-b", br, ICS55_REPO, str(ics55_dir)], CACHE_DIR, check=False)
            if r.returncode == 0 and ics55_lib.exists():
                break
            shutil.rmtree(ics55_dir, ignore_errors=True)

    pdk = "icsprout55" if ics55_lib.exists() else "nangate45"
    print(f"Selected PDK={pdk}")

    # 1. Built-in GCD sample STA
    run(["make", "sta", "DESIGN=gcd", f"PDK={pdk}"], CACHE_DIR)
    gcd_rpts = list((CACHE_DIR / "result").rglob("gcd.rpt"))
    assert gcd_rpts and gcd_rpts[0].stat().st_size > 0, "yosys-sta GCD .rpt missing or empty"

    # 2. Custom xr_sync_fifo_sta design
    custom_dir = CACHE_DIR / "examples/xr_sync_fifo_sta"
    custom_dir.mkdir(parents=True, exist_ok=True)
    fifo_v = custom_dir / "xr_sync_fifo_sta.v"
    fifo_v.write_text(FIFO_V, encoding="utf-8")
    run(
        [
            "make",
            "sta",
            "DESIGN=xr_sync_fifo_sta",
            f"PDK={pdk}",
            f"RTL_FILES={fifo_v}",
            "CLK_PORT_NAME=clk",
            "CLK_FREQ_MHZ=500",
        ],
        CACHE_DIR,
    )
    fifo_rpts = list((CACHE_DIR / "result").rglob("xr_sync_fifo_sta.rpt"))
    assert fifo_rpts and fifo_rpts[0].stat().st_size > 0, "yosys-sta FIFO .rpt missing or empty"
    print("yosys_sta: ALL PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
