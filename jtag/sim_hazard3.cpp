#include "Vtb_jtag_hazard3.h"
#include "verilated.h"
#include "rbb_server.hpp"

#include <string>

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    std::string port_file;
    for (int i = 1; i + 1 < argc; ++i) {
        if (std::string(argv[i]) == "--port-file") port_file = argv[i + 1];
    }
    auto* top = new Vtb_jtag_hazard3;
    top->clk = 0; top->jtag_tck = 0; top->jtag_tms = 0; top->jtag_tdi = 0;
    top->rst_n = 1; top->eval();
    top->rst_n = 0; top->eval();
    for (int i = 0; i < 16; ++i) {
        top->clk = 0; top->jtag_tck = 0; top->eval();
        top->clk = 1; top->jtag_tck = 1; top->eval();
    }
    top->jtag_tck = 0; top->eval();
    top->rst_n = 1; top->eval();
    // Let CPU run a few cycles before JTAG attaches
    for (int i = 0; i < 64; ++i) {
        top->clk = 0; top->eval();
        top->clk = 1; top->eval();
    }

    int rc = run_rbb_server(port_file, [&](int tck, int tms, int tdi, int, int, int cycs) -> int {
        top->jtag_tck = tck;
        top->jtag_tms = tms;
        top->jtag_tdi = tdi;
        for (int i = 0; i < cycs; ++i) {
            top->clk = 0; top->eval();
            top->clk = 1; top->eval();
        }
        return top->jtag_tdo ? 1 : 0;
    }, 8);

    delete top;
    return rc;
}
