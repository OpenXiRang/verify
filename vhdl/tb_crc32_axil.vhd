library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity tb_crc32_axil is
end entity tb_crc32_axil;

architecture sim of tb_crc32_axil is
  signal clk     : std_logic := '0';
  signal rst_n   : std_logic := '0';
  signal wr_en   : std_logic := '0';
  signal wr_addr : std_logic_vector(7 downto 0) := (others => '0');
  signal wr_data : std_logic_vector(31 downto 0) := (others => '0');
  signal rd_data : std_logic_vector(31 downto 0);
begin
  dut: entity work.crc32_axil
    port map (
      clk => clk, rst_n => rst_n, wr_en => wr_en,
      wr_addr => wr_addr, wr_data => wr_data, rd_data => rd_data
    );

  process
    constant msg : string := "123456789";
  begin
    rst_n <= '0';
    clk <= '0'; wait for 5 ns; clk <= '1'; wait for 5 ns;
    rst_n <= '1';
    for i in msg'range loop
      wr_en <= '1';
      wr_addr <= x"04";
      wr_data <= std_logic_vector(to_unsigned(character'pos(msg(i)), 32));
      clk <= '0'; wait for 5 ns; clk <= '1'; wait for 5 ns;
    end loop;
    wr_en <= '0';
    clk <= '0'; wait for 5 ns; clk <= '1'; wait for 5 ns;

    assert rd_data = x"CBF43926"
      report "CRC32 mismatch: got 0x" & to_hstring(rd_data)
      severity failure;
    report "VHDL_CRC32_PASS";
    std.env.finish;
  end process;
end architecture sim;
