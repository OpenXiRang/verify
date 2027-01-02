// Two-slave MMIO interconnect (uart0 @ 0x1000_0000, gpio0 @ 0x1001_0000) with W1C IRQ status (BP59).
`timescale 1ns/1ps

module SocMmioW1cTop (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        bus_we,
    input  wire [31:0] bus_addr,
    input  wire [31:0] bus_wdata,
    output wire [31:0] bus_rdata,
    output wire [31:0] uart_ctrl_q,
    output wire [31:0] gpio_ctrl_q
);
    localparam [31:0] UART_BASE  = 32'h1000_0000;
    localparam [31:0] GPIO_BASE  = 32'h1001_0000;
    localparam [31:0] SLAVE_MASK = 32'hFFFF_F000;
    localparam [31:0] RW_MASK    = 32'h0000_0301;
    localparam [31:0] W1C_MASK   = 32'h0000_0010;

    wire sel_uart = ((bus_addr & SLAVE_MASK) == UART_BASE);
    wire sel_gpio = ((bus_addr & SLAVE_MASK) == GPIO_BASE);

    reg [31:0] uart_ctrl_r;
    reg [31:0] gpio_ctrl_r;

    wire [31:0] uart_next = (bus_wdata & RW_MASK) | ((uart_ctrl_r & W1C_MASK) & ~(bus_wdata & W1C_MASK));
    wire [31:0] gpio_next = (bus_wdata & RW_MASK) | ((gpio_ctrl_r & W1C_MASK) & ~(bus_wdata & W1C_MASK));

    always @(posedge clk) begin
        if (!rst_n) begin
            uart_ctrl_r <= 32'h0000_0011;
            gpio_ctrl_r <= 32'h0000_0011;
        end else begin
            if (bus_we && sel_uart) begin
                uart_ctrl_r <= uart_next;
            end
            if (bus_we && sel_gpio) begin
                gpio_ctrl_r <= gpio_next;
            end
        end
    end

    assign uart_ctrl_q = uart_ctrl_r;
    assign gpio_ctrl_q = gpio_ctrl_r;
    assign bus_rdata   = sel_uart ? uart_ctrl_r : (sel_gpio ? gpio_ctrl_r : 32'h0000_0000);
endmodule
