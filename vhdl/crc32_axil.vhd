library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity crc32_axil is
  port (
    clk       : in  std_logic;
    rst_n     : in  std_logic;
    wr_en     : in  std_logic;
    wr_addr   : in  std_logic_vector(7 downto 0);
    wr_data   : in  std_logic_vector(31 downto 0);
    rd_data   : out std_logic_vector(31 downto 0)
  );
end entity crc32_axil;

architecture rtl of crc32_axil is
  signal crc_r : std_logic_vector(31 downto 0) := x"FFFFFFFF";

  function crc32_byte(c : std_logic_vector(31 downto 0); d : std_logic_vector(7 downto 0))
    return std_logic_vector is
    variable v : std_logic_vector(31 downto 0) := c;
    variable b : std_logic;
  begin
    v := v xor (x"000000" & d);
    for i in 0 to 7 loop
      b := v(0);
      v := '0' & v(31 downto 1);
      if b = '1' then
        v := v xor x"EDB88320";
      end if;
    end loop;
    return v;
  end function;
begin
  process(clk)
  begin
    if rising_edge(clk) then
      if rst_n = '0' then
        crc_r <= x"FFFFFFFF";
      elsif wr_en = '1' then
        if wr_addr = x"00" then
          crc_r <= x"FFFFFFFF";
        elsif wr_addr = x"04" then
          crc_r <= crc32_byte(crc_r, wr_data(7 downto 0));
        end if;
      end if;
    end if;
  end process;

  rd_data <= not crc_r;
end architecture rtl;
