#include "Vlightsss_dut.h"
#include "verilated.h"
#include "verilated_vcd_c.h"
#include "lightsss.hpp"
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

static void usage(const char *p) {
  std::fprintf(stderr, "Usage: %s --cycles N --snap-every S --inject-fault C --vcd PATH\n", p);
}

int main(int argc, char **argv) {
  Verilated::commandArgs(argc, argv);
  uint64_t max_cycles = 1000;
  uint64_t snap_every = 100;
  uint64_t fault_cycle = 0;
  std::string vcd_path = "fault.vcd";

  for (int i = 1; i < argc; i++) {
    if (std::strcmp(argv[i], "--cycles") == 0 && i + 1 < argc) max_cycles = std::strtoull(argv[++i], nullptr, 0);
    else if (std::strcmp(argv[i], "--snap-every") == 0 && i + 1 < argc) snap_every = std::strtoull(argv[++i], nullptr, 0);
    else if (std::strcmp(argv[i], "--inject-fault") == 0 && i + 1 < argc) fault_cycle = std::strtoull(argv[++i], nullptr, 0);
    else if (std::strcmp(argv[i], "--vcd") == 0 && i + 1 < argc) vcd_path = argv[++i];
  }

  Verilated::traceEverOn(true);
  auto *top = new Vlightsss_dut;
  VerilatedVcdC *tfp = nullptr;
  LightSSS lightsss(2);

  uint64_t main_time = 0;
  top->clk = 0;
  top->rst_n = 0;
  for (int i = 0; i < 4; i++) {
    top->clk ^= 1;
    top->eval();
  }
  top->rst_n = 1;

  for (uint64_t cyc = 1; cyc <= max_cycles; cyc++) {
    main_time += 1;
    top->clk = 1;
    top->eval();
    if (tfp) tfp->dump(main_time);

    main_time += 1;
    top->clk = 0;
    top->eval();
    if (tfp) tfp->dump(main_time);

    if (!lightsss.is_child()) {
      if (fault_cycle > 0 && cyc == fault_cycle) {
        std::printf("[LightSSS] fault detected at cycle=%llu (acc=0x%08x), waking snapshot child\n",
                    (unsigned long long)cyc, top->acc_o);
        lightsss.wakeup_child(cyc);
        delete top;
        return 2;
      }
      if (snap_every > 0 && (cyc % snap_every) == 0) {
        int res = lightsss.do_fork();
        if (res == LightSSS::FORK_CHILD) {
          tfp = new VerilatedVcdC;
          top->trace(tfp, 99);
          tfp->open(vcd_path.c_str());
          tfp->dump(main_time);
          std::printf("[LightSSS-Child] woke up at cycle=%llu time=%llu -> dumping until cycle=%llu\n",
                      (unsigned long long)cyc, (unsigned long long)main_time,
                      (unsigned long long)lightsss.get_end_cycles());
        } else if (res == LightSSS::FORK_ERROR) {
          delete top;
          return 1;
        }
      }
    } else {
      if (cyc >= lightsss.get_end_cycles()) {
        tfp->close();
        std::fflush(nullptr);
        _exit(0);
      }
    }
  }

  lightsss.do_clear();
  delete top;
  std::printf("[LightSSS] completed %llu cycles cleanly without VCD dump\n", (unsigned long long)max_cycles);
  return 0;
}
