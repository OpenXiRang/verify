#!/usr/bin/env python3
"""Full VHDL-2008 verification: VSG lint, VUnit (GHDL + NVC), GHDL+Yosys+SBY PSL formal, cocotb."""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

VHD_DUT = """library ieee;
  use ieee.std_logic_1164.all;
  use ieee.numeric_std.all;

entity xr_vhdl_cnt is
  port (
    clk   : in    std_logic;
    rst_n : in    std_logic;
    en    : in    std_logic;
    cnt   : out   std_logic_vector(3 downto 0)
  );
end entity xr_vhdl_cnt;

architecture rtl of xr_vhdl_cnt is

  signal r_cnt : unsigned(3 downto 0);

begin

  cnt <= std_logic_vector(r_cnt);

  p_cnt : process (clk, rst_n) is
  begin

    if (rst_n = '0') then
      r_cnt <= (others => '0');
    elsif rising_edge(clk) then
      if (en = '1') then
        if (r_cnt = to_unsigned(9, 4)) then
          r_cnt <= (others => '0');
        else
          r_cnt <= r_cnt + 1;
        end if;
      end if;
    end if;

  end process p_cnt;

  -- psl default clock is rising_edge(clk);
  -- psl restrict {rst_n = '0'; true[*]};
  -- psl assert always (r_cnt <= to_unsigned(9, 4));
  -- psl cover {r_cnt = to_unsigned(9, 4)};

end architecture rtl;
"""

VHD_VUNIT_TB = """library ieee;
  use ieee.std_logic_1164.all;
  use ieee.numeric_std.all;

library vunit_lib;
  context vunit_lib.vunit_context;

entity tb_xr_vhdl_cnt is
  generic (
    runner_cfg : string
  );
end entity tb_xr_vhdl_cnt;

architecture tb of tb_xr_vhdl_cnt is

  signal clk   : std_logic := '0';
  signal rst_n : std_logic := '0';
  signal en    : std_logic := '0';
  signal cnt   : std_logic_vector(3 downto 0);

begin

  clk <= not clk after 5 ns;

  u_dut : entity work.xr_vhdl_cnt
    port map (
      clk   => clk,
      rst_n => rst_n,
      en    => en,
      cnt   => cnt
    );

  p_main : process is
  begin
    test_runner_setup(runner, runner_cfg);
    rst_n <= '0';
    en    <= '0';
    wait for 20 ns;
    rst_n <= '1';
    en    <= '1';
    wait for 100 ns;
    check_equal(to_integer(unsigned(cnt)), 0, "BCD counter should wrap 9->0 after 10 cycles");
    test_runner_cleanup(runner);
  end process p_main;

end architecture tb;
"""

VUNIT_RUN_PY = """from vunit import VUnit
vu = VUnit.from_argv()
vu.add_vhdl_builtins()
lib = vu.add_library("lib")
lib.add_source_files("xr_vhdl_cnt.vhd")
lib.add_source_files("tb_xr_vhdl_cnt.vhd")
vu.main()
"""

SBY_VHDL = """[tasks]
bmc
prove

[options]
bmc: mode bmc
bmc: depth 14
prove: mode prove
prove: depth 14

[engines]
smtbmc z3

[script]
plugin -i ghdl
ghdl -fpsl --std=08 {vhd_file} -e xr_vhdl_cnt
prep -top xr_vhdl_cnt

[files]
{vhd_file}
"""

COCOTB_VHDL_TEST = """import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge


@cocotb.test()
async def test_vhdl_bcd_counter(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.en.value = 0
    for _ in range(2):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    dut.en.value = 1
    for expected in list(range(10)) + [0]:
        await ReadOnly()
        assert int(dut.cnt.value) == expected
        await RisingEdge(dut.clk)
"""

COCOTB_VHDL_MAKE = """TOPLEVEL_LANG = vhdl
VHDL_SOURCES = $(PWD)/xr_vhdl_cnt.vhd
TOPLEVEL = xr_vhdl_cnt
COCOTB_TEST_MODULES = test_vhdl_cnt
SIM = ghdl
EXTRA_ARGS = --std=08
include $(shell cocotb-config --makefiles)/Makefile.sim
"""


def run(cmd, cwd, env=None, expect_fail=False):
    print(f"$ {' '.join(cmd)}")
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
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
    with tempfile.TemporaryDirectory(prefix="xr_vhdl_full_") as tmp:
        work = pathlib.Path(tmp)
        dut_vhd = work / "xr_vhdl_cnt.vhd"
        dut_vhd.write_text(VHD_DUT, encoding="utf-8")
        dut_bug = work / "xr_vhdl_cnt_bug.vhd"
        dut_bug.write_text(
            VHD_DUT.replace("if (r_cnt = to_unsigned(9, 4)) then", "if (r_cnt = to_unsigned(15, 4)) then"),
            encoding="utf-8",
        )

        # 1. VSG lint
        if shutil.which("vsg") or in_ci:
            run(["vsg", "-f", str(dut_vhd)], work)

        # 2. VUnit dual-sim (GHDL + NVC) with JUnit XML
        has_vunit = False
        try:
            import vunit  # noqa: F401
            has_vunit = True
        except ImportError:
            if in_ci:
                raise
        if has_vunit:
            (work / "tb_xr_vhdl_cnt.vhd").write_text(VHD_VUNIT_TB, encoding="utf-8")
            (work / "run.py").write_text(VUNIT_RUN_PY, encoding="utf-8")
            for sim in ["ghdl", "nvc"]:
                if not shutil.which(sim):
                    if in_ci:
                        raise RuntimeError(f"{sim} not found in PATH")
                    continue
                env = os.environ.copy()
                env["VUNIT_SIMULATOR"] = sim
                xml_out = work / f"vunit_{sim}.xml"
                run([sys.executable, "run.py", "--xunit-xml", str(xml_out)], work, env=env)
                root = ET.parse(xml_out).getroot()
                for ts in root.iter("testsuite"):
                    assert int(ts.attrib.get("failures", "0")) == 0
                    assert int(ts.attrib.get("errors", "0")) == 0

        # 3. GHDL + Yosys + SBY PSL formal + negative mutation
        if shutil.which("sby") and (shutil.which("yosys") or in_ci):
            # Test if ghdl yosys module is available
            probe = subprocess.run(
                ["yosys", "-m", "ghdl", "-p", "help ghdl"],
                capture_output=True,
                text=True,
            )
            if (probe.returncode == 0 and "ghdl [options]" in probe.stdout) or in_ci:
                (work / "vhdl_cnt.sby").write_text(
                    SBY_VHDL.format(vhd_file="xr_vhdl_cnt.vhd"), encoding="utf-8"
                )
                run(["sby", "-f", "vhdl_cnt.sby"], work)

                (work / "vhdl_cnt_bug.sby").write_text(
                    SBY_VHDL.format(vhd_file="xr_vhdl_cnt_bug.vhd"), encoding="utf-8"
                )
                run(["sby", "-f", "vhdl_cnt_bug.sby", "bmc"], work, expect_fail=True)
                print("VHDL PSL negative mutation check: caught overflow > 9")

        # 4. cocotb on GHDL
        if (shutil.which("cocotb-config") and shutil.which("ghdl")) or in_ci:
            (work / "test_vhdl_cnt.py").write_text(COCOTB_VHDL_TEST, encoding="utf-8")
            (work / "Makefile").write_text(COCOTB_VHDL_MAKE, encoding="utf-8")
            run(["make", "clean"], work)
            run(["make"], work)
            root = ET.parse(work / "results.xml").getroot()
            for ts in root.iter("testsuite"):
                assert int(ts.attrib.get("failures", "0")) == 0
                assert int(ts.attrib.get("errors", "0")) == 0

    print("vhdl_full: ALL PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
