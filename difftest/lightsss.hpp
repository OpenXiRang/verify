#pragma once
// Lightweight fork-based snapshot waveform dumper (adapted from OpenXiangShan/chiplab LightSSS, Mulan PSL v2).
#include <atomic>
#include <csignal>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <deque>
#include <sys/mman.h>
#include <sys/wait.h>
#include <unistd.h>

class LightSSS {
public:
  enum ForkResult { FORK_OK = 0, FORK_ERROR = 1, FORK_CHILD = 2 };

private:
  struct ShmState {
    std::atomic<bool> flag{false};
    std::atomic<bool> notgood{false};
    std::atomic<uint64_t> end_cycles{0};
    std::atomic<pid_t> target_pid{0};
  };

  size_t slot_size_;
  ShmState *shm_ = nullptr;
  std::deque<pid_t> pid_slot_;
  bool child_ = false;
  bool exited_ = false;

  void reap_pid(pid_t p) {
    kill(p, SIGKILL);
    int st = 0;
    waitpid(p, &st, 0);
  }

public:
  explicit LightSSS(size_t slot_size = 2) : slot_size_(slot_size) {
    void *p = mmap(nullptr, sizeof(ShmState), PROT_READ | PROT_WRITE,
                   MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    if (p == MAP_FAILED) {
      std::perror("LightSSS mmap");
      std::exit(EXIT_FAILURE);
    }
    shm_ = new (p) ShmState();
  }

  ~LightSSS() {
    if (!child_) {
      do_clear();
    }
    if (shm_) {
      munmap(shm_, sizeof(ShmState));
      shm_ = nullptr;
    }
  }

  LightSSS(const LightSSS &) = delete;
  LightSSS &operator=(const LightSSS &) = delete;

  int do_fork() {
    if (child_) return FORK_ERROR;
    while (pid_slot_.size() >= slot_size_) {
      pid_t oldest = pid_slot_.back();
      pid_slot_.pop_back();
      reap_pid(oldest);
    }
    std::fflush(stdout);
    std::fflush(stderr);
    pid_t pid = fork();
    if (pid < 0) {
      std::perror("LightSSS fork");
      return FORK_ERROR;
    }
    if (pid != 0) {
      pid_slot_.push_front(pid);
      return FORK_OK;
    }
    child_ = true;
    while (!shm_->flag.load(std::memory_order_acquire)) {
      usleep(10000);
    }
    if (!shm_->notgood.load(std::memory_order_acquire) ||
        shm_->target_pid.load(std::memory_order_acquire) != getpid()) {
      _exit(0);
    }
    return FORK_CHILD;
  }

  int wakeup_child(uint64_t cycles) {
    if (pid_slot_.empty()) return -1;
    pid_t oldest = pid_slot_.back();
    pid_slot_.pop_back();
    while (!pid_slot_.empty()) {
      pid_t p = pid_slot_.front();
      pid_slot_.pop_front();
      reap_pid(p);
    }
    std::fflush(stdout);
    std::fflush(stderr);
    shm_->end_cycles.store(cycles, std::memory_order_release);
    shm_->target_pid.store(oldest, std::memory_order_release);
    shm_->notgood.store(true, std::memory_order_release);
    shm_->flag.store(true, std::memory_order_release);
    int st = 0;
    waitpid(oldest, &st, 0);
    exited_ = true;
    return st;
  }

  void do_clear() {
    while (!pid_slot_.empty()) {
      pid_t p = pid_slot_.back();
      pid_slot_.pop_back();
      reap_pid(p);
    }
  }

  bool is_child() const { return child_; }
  uint64_t get_end_cycles() const { return shm_->end_cycles.load(std::memory_order_acquire); }
};
