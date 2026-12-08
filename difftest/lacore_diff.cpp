#include "Vlacore_top.h"
#include "Vlacore_top___024root.h"
#include "verilated.h"
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <string>
#include <vector>

struct NemuState {
  uint32_t gpr[32];
  uint32_t csr[26];
  uint32_t this_pc;
};
static_assert(sizeof(NemuState) == 236, "NEMU DIFFTEST_REG_SIZE mismatch");

constexpr uint32_t PROG_BASE = 0x1c000000u;

int main(int argc, char **argv) {
  Verilated::commandArgs(argc, argv);
  std::string nemu_so;
  for (int i = 1; i < argc; i++) {
    if (std::strcmp(argv[i], "--nemu") == 0 && i + 1 < argc) nemu_so = argv[++i];
  }
  if (nemu_so.empty()) {
    std::fprintf(stderr, "Usage: %s --nemu SO\\n", argv[0]);
    return 1;
  }

  // Exact instruction sequence from OpenXiRang/lacore/htest/lacore_tb.sv
  const uint32_t prog[] = {
      0x02804004u, // ADDI.W r4, r0, 16
      0x02808405u, // ADDI.W r5, r0, 33
      0x02802406u, // ADDI.W r6, r0, 9
      0x001018A7u, // ADD.W  r7, r5, r6 -> 42
      0x29800087u, // ST.W   r7, r4, 0
      0x28800088u, // LD.W   r8, r4, 0
      0x002A0000u, // BREAK  0
  };
  const size_t n_insns = sizeof(prog) / sizeof(prog[0]);

  void *dl = dlopen(nemu_so.c_str(), RTLD_LAZY);
  if (!dl) { std::fprintf(stderr, "dlopen: %s\\n", dlerror()); return 1; }
  auto difftest_init = reinterpret_cast<void (*)()>(dlsym(dl, "difftest_init"));
  auto difftest_memcpy = reinterpret_cast<void (*)(uint32_t, void *, size_t, bool)>(dlsym(dl, "difftest_memcpy"));
  auto difftest_regcpy = reinterpret_cast<void (*)(void *, bool, bool)>(dlsym(dl, "difftest_regcpy"));
  auto difftest_exec = reinterpret_cast<void (*)(uint64_t)>(dlsym(dl, "difftest_exec"));

  difftest_init();
  difftest_memcpy(PROG_BASE, const_cast<uint32_t *>(prog), sizeof(prog), true);
  uint8_t zero_dmem[256] = {0};
  difftest_memcpy(0x00000000u, zero_dmem, sizeof(zero_dmem), true);

  auto *dut = new Vlacore_top;
  dut->clk = 0;
  dut->rst_n = 0;
  dut->imem_we = 0;
  dut->imem_addr = 0;
  dut->imem_wdata = 0;
  dut->eval();

  for (size_t i = 0; i < n_insns; i++) {
    dut->clk = 0; dut->eval();
    dut->imem_we = 1;
    dut->imem_addr = static_cast<uint8_t>(i);
    dut->imem_wdata = prog[i];
    dut->clk = 1; dut->eval();
    dut->imem_we = 0;
  }

  dut->clk = 0; dut->rst_n = 1; dut->eval();

  uint64_t commits = 0;
  for (int cyc = 0; cyc < 32; cyc++) {
    dut->clk = 1; dut->eval();
    dut->clk = 0; dut->eval();

    if (dut->done_o) break;

    difftest_exec(1);
    NemuState post{};
    difftest_regcpy(&post, false, false);
    uint32_t expected_pc = PROG_BASE + static_cast<uint32_t>(commits) * 4u;
    if (post.this_pc != expected_pc) {
      std::fprintf(stderr, "lacore PC sync error: ref=0x%08x expected=0x%08x\\n", post.this_pc, expected_pc);
      delete dut;
      dlclose(dl);
      return 1;
    }

    // Note: lacore executes 1 instruction per posedge (ADDI.W / ADD.W / ST.W / LD.W) and sets done_o on BREAK.
    if (dut->err_o) {
      std::fprintf(stderr, "lacore err_o asserted at step=%llu\\n", (unsigned long long)commits);
      delete dut;
      dlclose(dl);
      return 1;
    }
    for (int r = 0; r < 32; r++) {
      uint32_t dut_val = dut->rootp->lacore_top__DOT__r[r];
      if (dut_val != post.gpr[r]) {
        std::fprintf(stderr, "lacore vs la32-nemu mismatch step=%llu r%d: lacore=0x%08x vs la32-nemu=0x%08x\\n",
                     (unsigned long long)commits, r, dut_val, post.gpr[r]);
        delete dut;
        dlclose(dl);
        return 1;
      }
    }
    commits++;
  }

  if (!dut->done_o || dut->err_o || dut->result_o != 42u) {
    std::fprintf(stderr, "lacore final check failed: done=%d err=%d result=%u\\n",
                 dut->done_o, dut->err_o, dut->result_o);
    delete dut;
    dlclose(dl);
    return 1;
  }

  std::printf("[Difftest-LA] lacore vs la32-nemu: %llu/%llu instructions EXACT MATCH (result=%u)\\n",
              (unsigned long long)commits, (unsigned long long)commits, dut->result_o);
  delete dut;
  dlclose(dl);
  return 0;
}
