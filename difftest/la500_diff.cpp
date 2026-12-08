#include "Vcore_top.h"
#include "verilated.h"
#include "verilated_vcd_c.h"
#include "lightsss.hpp"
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
static_assert(offsetof(NemuState, this_pc) == 232, "NEMU this_pc offset mismatch");

constexpr uint32_t RAM_BASE = 0x1c000000u;
constexpr uint32_t RAM_SIZE = 0x00100000u; // 1 MiB covering 0x1c000000..0x1c0fffff

static inline uint32_t ram_read(const std::vector<uint8_t> &ram, uint32_t paddr) {
  if (paddr >= RAM_BASE && paddr + 4 <= RAM_BASE + RAM_SIZE) {
    uint32_t off = paddr - RAM_BASE;
    uint32_t v = 0;
    std::memcpy(&v, &ram[off], 4);
    return v;
  }
  return 0;
}

static inline void ram_write(std::vector<uint8_t> &ram, uint32_t paddr, uint32_t wdata, uint8_t wstrb) {
  if (paddr >= RAM_BASE && paddr + 4 <= RAM_BASE + RAM_SIZE) {
    uint32_t off = paddr - RAM_BASE;
    for (int b = 0; b < 4; b++) {
      if (wstrb & (1u << b)) ram[off + b] = (wdata >> (b * 8)) & 0xffu;
    }
  }
}

int main(int argc, char **argv) {
  Verilated::commandArgs(argc, argv);
  std::string bin_path, nemu_so, vcd_path;
  uint32_t halt_pc = 0;
  uint64_t max_cycles = 50000;
  uint64_t snap_every = 20;

  for (int i = 1; i < argc; i++) {
    if (std::strcmp(argv[i], "--bin") == 0 && i + 1 < argc) bin_path = argv[++i];
    else if (std::strcmp(argv[i], "--nemu") == 0 && i + 1 < argc) nemu_so = argv[++i];
    else if (std::strcmp(argv[i], "--halt-pc") == 0 && i + 1 < argc) halt_pc = std::strtoul(argv[++i], nullptr, 0);
    else if (std::strcmp(argv[i], "--vcd") == 0 && i + 1 < argc) vcd_path = argv[++i];
    else if (std::strcmp(argv[i], "--max-cycles") == 0 && i + 1 < argc) max_cycles = std::strtoull(argv[++i], nullptr, 0);
  }
  if (bin_path.empty() || nemu_so.empty() || halt_pc == 0) {
    std::fprintf(stderr, "Usage: %s --bin FILE --nemu SO --halt-pc HEX [--vcd FILE]\\n", argv[0]);
    return 1;
  }

  FILE *fp = std::fopen(bin_path.c_str(), "rb");
  if (!fp) { std::perror("fopen bin"); return 1; }
  std::vector<uint8_t> ram(RAM_SIZE, 0);
  size_t nread = std::fread(ram.data(), 1, RAM_SIZE, fp);
  std::fclose(fp);
  if (nread == 0) { std::fprintf(stderr, "Empty program bin\\n"); return 1; }

  void *dl = dlopen(nemu_so.c_str(), RTLD_LAZY);
  if (!dl) { std::fprintf(stderr, "dlopen: %s\\n", dlerror()); return 1; }
  auto difftest_init = reinterpret_cast<void (*)()>(dlsym(dl, "difftest_init"));
  auto difftest_memcpy = reinterpret_cast<void (*)(uint32_t, void *, size_t, bool)>(dlsym(dl, "difftest_memcpy"));
  auto difftest_regcpy = reinterpret_cast<void (*)(void *, bool, bool)>(dlsym(dl, "difftest_regcpy"));
  auto difftest_exec = reinterpret_cast<void (*)(uint64_t)>(dlsym(dl, "difftest_exec"));
  if (!difftest_init || !difftest_memcpy || !difftest_regcpy || !difftest_exec) {
    std::fprintf(stderr, "Missing difftest symbols in %s\\n", nemu_so.c_str());
    return 1;
  }

  difftest_init();
  difftest_memcpy(RAM_BASE, ram.data(), nread, true); // DIFFTEST_TO_REF=1

  Verilated::traceEverOn(true);
  auto *top = new Vcore_top;
  VerilatedVcdC *tfp = nullptr;
  LightSSS lightsss(2);

  // AXI3 slave state
  bool r_active = false;
  uint32_t r_addr = 0;
  uint8_t r_id = 0, r_len = 0, r_beat = 0;

  bool aw_seen = false, w_seen = false, b_active = false;
  uint32_t aw_addr = 0;
  uint8_t aw_id = 0;

  uint32_t dut_gpr[32] = {0};
  uint64_t commits = 0;
  uint64_t main_time = 0;

  top->aclk = 0;
  top->aresetn = 0;
  top->intrpt = 0;
  top->arready = 1;
  top->awready = 1;
  top->wready = 1;
  top->rvalid = 0;
  top->rid = 0;
  top->rdata = 0;
  top->rresp = 0;
  top->rlast = 0;
  top->bvalid = 0;
  top->bid = 0;
  top->bresp = 0;
  top->break_point = 0;
  top->infor_flag = 0;
  top->reg_num = 0;

  for (int i = 0; i < 10; i++) {
    top->aclk = 0; top->eval();
    top->aclk = 1; top->eval();
  }
  top->aresetn = 1;

  for (uint64_t cyc = 1; cyc <= max_cycles; cyc++) {
    // Drive combinational AXI ready/valid outputs cleanly from registered slave state
    top->arready = r_active ? 0 : 1;
    top->rvalid = r_active ? 1 : 0;
    top->rid = r_id;
    top->rdata = r_active ? ram_read(ram, r_addr + (uint32_t(r_beat) << 2)) : 0;
    top->rresp = 0;
    top->rlast = (r_active && r_beat == r_len) ? 1 : 0;

    top->awready = (!aw_seen && !b_active) ? 1 : 0;
    top->wready = (!w_seen && !b_active) ? 1 : 0;
    top->bvalid = b_active ? 1 : 0;
    top->bid = aw_id;
    top->bresp = 0;

    top->eval();

    bool ar_hs = top->arvalid && top->arready;
    bool r_hs  = top->rvalid && top->rready;
    bool aw_hs = top->awvalid && top->awready;
    bool w_hs  = top->wvalid && top->wready;
    bool b_hs  = top->bvalid && top->bready;

    uint8_t  s_arid   = top->arid;
    uint32_t s_araddr = top->araddr;
    uint8_t  s_arlen  = top->arlen;
    uint32_t s_awaddr = top->awaddr;
    uint8_t  s_awid   = top->awid;
    uint32_t s_wdata  = top->wdata;
    uint8_t  s_wstrb  = top->wstrb;
    bool     s_wlast  = top->wlast;

    uint32_t wb_valid = top->ws_valid;
    uint32_t wb_pc    = top->debug0_wb_pc;
    uint32_t wb_wen   = top->debug0_wb_rf_wen;
    uint32_t wb_wnum  = top->debug0_wb_rf_wnum;
    uint32_t wb_wdata = top->debug0_wb_rf_wdata;
    uint32_t wb_inst  = top->debug0_wb_inst;

    main_time += 1;
    top->aclk = 1;
    top->eval();
    if (tfp) tfp->dump(main_time);

    // Update AXI3 slave state on clock edge using pre-clock sampled AXI signals
    if (r_hs) {
      if (r_beat == r_len) r_active = false;
      else r_beat++;
    }
    if (ar_hs) {
      r_active = true;
      r_id = s_arid;
      r_addr = s_araddr & ~3u;
      r_len = s_arlen;
      r_beat = 0;
    }

    if (b_hs) b_active = false;
    if (aw_hs) {
      aw_seen = true;
      aw_addr = s_awaddr & ~3u;
      aw_id = s_awid;
    }
    if (w_hs) {
      uint32_t beat_addr = aw_seen ? aw_addr : (s_awaddr & ~3u);
      ram_write(ram, beat_addr, s_wdata, s_wstrb & 0xfu);
      aw_addr += 4;
      if (s_wlast) w_seen = true;
    }
    if (aw_seen && w_seen) {
      aw_seen = false;
      w_seen = false;
      b_active = true;
    }

    main_time += 1;
    top->aclk = 0;
    top->eval();
    if (tfp) tfp->dump(main_time);

    if (!lightsss.is_child()) {
      if (wb_valid) {
        if (wb_pc == halt_pc) {
          lightsss.do_clear();
          delete top;
          dlclose(dl);
          std::printf("[Difftest-LA] la500 vs la32-nemu: %llu/%llu instructions EXACT MATCH\\n",
                      (unsigned long long)commits, (unsigned long long)commits);
          return 0;
        }

        difftest_exec(1);
        NemuState post_ref{};
        difftest_regcpy(&post_ref, false, false);
        if (post_ref.this_pc != wb_pc) {
          std::fprintf(stderr,
                       "[Difftest-LA] FAIL step=%llu pc mismatch: la500=0x%08x vs la32-nemu=0x%08x (inst=0x%08x)\\n",
                       (unsigned long long)commits, wb_pc, post_ref.this_pc, wb_inst);
          lightsss.wakeup_child(cyc);
          delete top;
          dlclose(dl);
          return 2;
        }

        if ((wb_wen & 1u) && wb_wnum != 0 && wb_wnum < 32) {
          dut_gpr[wb_wnum] = wb_wdata;
        }
        for (int r = 0; r < 32; r++) {
          if (dut_gpr[r] != post_ref.gpr[r]) {
            std::fprintf(stderr,
                         "[Difftest-LA] FAIL step=%llu pc=0x%08x r%d mismatch: la500=0x%08x vs la32-nemu=0x%08x (inst=0x%08x)\\n",
                         (unsigned long long)commits, wb_pc, r, dut_gpr[r], post_ref.gpr[r], wb_inst);
            lightsss.wakeup_child(cyc);
            delete top;
            dlclose(dl);
            return 2;
          }
        }
        commits++;
      }

      if (!vcd_path.empty() && (cyc == 1 || (cyc % snap_every) == 0)) {
        int res = lightsss.do_fork();
        if (res == LightSSS::FORK_CHILD) {
          tfp = new VerilatedVcdC;
          top->trace(tfp, 99);
          tfp->open(vcd_path.c_str());
          tfp->dump(main_time);
        } else if (res == LightSSS::FORK_ERROR) {
          delete top;
          dlclose(dl);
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
  std::fprintf(stderr, "[Difftest-LA] la500 TIMEOUT after %llu cycles (%llu commits)\\n",
               (unsigned long long)max_cycles, (unsigned long long)commits);
  delete top;
  dlclose(dl);
  return 1;
}
