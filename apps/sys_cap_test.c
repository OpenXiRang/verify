#define _GNU_SOURCE
#include <assert.h>
#include <elf.h>
#include <errno.h>
#include <linux/bpf.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/ptrace.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/uio.h>
#include <sys/wait.h>
#include <unistd.h>

static volatile sig_atomic_t got_sigusr1 = 0;
static void sigusr1_handler(int sig) {
    (void)sig;
    got_sigusr1 = 1;
}

static void test_single_thread_and_signals(void) {
    struct sigaction sa = {0};
    sa.sa_handler = sigusr1_handler;
    assert(sigaction(SIGUSR1, &sa, NULL) == 0);
    assert(raise(SIGUSR1) == 0);
    assert(got_sigusr1 == 1);

    void *p = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    assert(p != MAP_FAILED);
    memcpy(p, "SINGLE_THREAD_OK", 17);
    assert(mprotect(p, 4096, PROT_READ) == 0);
    assert(strcmp((const char *)p, "SINGLE_THREAD_OK") == 0);
    assert(munmap(p, 4096) == 0);
    printf("SYS_CAP_SINGLE_PASS\n");
}

#define N_THREADS 4
static pthread_mutex_t mtx = PTHREAD_MUTEX_INITIALIZER;
static pthread_rwlock_t rwl = PTHREAD_RWLOCK_INITIALIZER;
static pthread_cond_t cv = PTHREAD_COND_INITIALIZER;
static pthread_barrier_t bar;
static atomic_long atomic_cnt = 0;
static long locked_cnt = 0;
static int cond_ready = 0;
static __thread int tls_tid = -1;

struct thr_arg {
    int id;
    int ncpus;
};

static void *mt_worker(void *arg) {
    struct thr_arg *ta = (struct thr_arg *)arg;
    tls_tid = ta->id;
    assert(tls_tid == ta->id);

    cpu_set_t cpuset;
    CPU_ZERO(&cpuset);
    CPU_SET(ta->id % ta->ncpus, &cpuset);
    (void)pthread_setaffinity_np(pthread_self(), sizeof(cpuset), &cpuset);

    pthread_barrier_wait(&bar);

    for (int i = 0; i < 2000; i++) {
        atomic_fetch_add(&atomic_cnt, 1);
        pthread_mutex_lock(&mtx);
        locked_cnt++;
        pthread_mutex_unlock(&mtx);
    }

    pthread_rwlock_rdlock(&rwl);
    assert(tls_tid == ta->id);
    pthread_rwlock_unlock(&rwl);

    if (ta->id == 0) {
        pthread_mutex_lock(&mtx);
        cond_ready = 1;
        pthread_cond_broadcast(&cv);
        pthread_mutex_unlock(&mtx);
    } else {
        pthread_mutex_lock(&mtx);
        while (!cond_ready) {
            pthread_cond_wait(&cv, &mtx);
        }
        pthread_mutex_unlock(&mtx);
    }
    return NULL;
}

static void test_multithread_pthread(void) {
    int ncpus = (int)sysconf(_SC_NPROCESSORS_ONLN);
    assert(ncpus >= 1);
    assert(pthread_barrier_init(&bar, NULL, N_THREADS) == 0);

    pthread_t th[N_THREADS];
    struct thr_arg args[N_THREADS];
    for (int i = 0; i < N_THREADS; i++) {
        args[i].id = i;
        args[i].ncpus = ncpus;
        assert(pthread_create(&th[i], NULL, mt_worker, &args[i]) == 0);
    }
    for (int i = 0; i < N_THREADS; i++) {
        assert(pthread_join(th[i], NULL) == 0);
    }
    pthread_barrier_destroy(&bar);

    assert(atomic_load(&atomic_cnt) == N_THREADS * 2000L);
    assert(locked_cnt == N_THREADS * 2000L);
    printf("SYS_CAP_PTHREAD_PASS cpus=%d\n", ncpus);
}

static void test_multiprocess_multitask(void) {
    /* fork + execve */
    pid_t ex = fork();
    assert(ex >= 0);
    if (ex == 0) {
        char *argv[] = {"/bin/busybox", "true", NULL};
        char *envp[] = {NULL};
        execve("/bin/busybox", argv, envp);
        _exit(127);
    }
    int st = 0;
    assert(waitpid(ex, &st, 0) == ex);
    assert(WIFEXITED(st) && WEXITSTATUS(st) == 0);

    /* 4 concurrent worker processes sharing MAP_SHARED + pipe */
    atomic_int *shm = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    assert(shm != MAP_FAILED);
    atomic_init(shm, 0);

    int pfd[2];
    assert(pipe(pfd) == 0);

    pid_t kids[4];
    for (int i = 0; i < 4; i++) {
        kids[i] = fork();
        assert(kids[i] >= 0);
        if (kids[i] == 0) {
            close(pfd[0]);
            for (int j = 0; j < 200; j++) {
                atomic_fetch_add(shm, 1);
                if ((j & 31) == 0) sched_yield();
            }
            char c = (char)('A' + i);
            assert(write(pfd[1], &c, 1) == 1);
            close(pfd[1]);
            _exit(0);
        }
    }
    close(pfd[1]);
    int sum = 0;
    for (int i = 0; i < 4; i++) {
        char c = 0;
        assert(read(pfd[0], &c, 1) == 1);
        sum += c;
    }
    close(pfd[0]);
    for (int i = 0; i < 4; i++) {
        assert(waitpid(kids[i], &st, 0) == kids[i]);
        assert(WIFEXITED(st) && WEXITSTATUS(st) == 0);
    }
    assert(atomic_load(shm) == 800);
    assert(sum == ('A' + 'B' + 'C' + 'D'));
    munmap(shm, 4096);
    printf("SYS_CAP_MULTIPROC_PASS\n");
}

static volatile unsigned long ptrace_target = 0x11223344UL;

static void test_ptrace(void) {
    pid_t child = fork();
    assert(child >= 0);
    if (child == 0) {
        assert(ptrace(PTRACE_TRACEME, 0, NULL, NULL) == 0);
        raise(SIGSTOP);
        (void)getpid();
        _exit((int)(ptrace_target & 0xFF));
    }

    int status = 0;
    assert(waitpid(child, &status, 0) == child);
    assert(WIFSTOPPED(status) && WSTOPSIG(status) == SIGSTOP);

    assert(ptrace(PTRACE_SYSCALL, child, NULL, NULL) == 0);
    assert(waitpid(child, &status, 0) == child);
    assert(WIFSTOPPED(status));

    unsigned long regs[64] = {0};
    struct iovec iov = { .iov_base = regs, .iov_len = sizeof(regs) };
    assert(ptrace(PTRACE_GETREGSET, child, (void *)(uintptr_t)NT_PRSTATUS, &iov) == 0);
    assert(iov.iov_len > 0);

    errno = 0;
    long orig = ptrace(PTRACE_PEEKDATA, child, (void *)&ptrace_target, NULL);
    assert(errno == 0 && (unsigned long)orig == 0x11223344UL);
    assert(ptrace(PTRACE_POKEDATA, child, (void *)&ptrace_target, (void *)(uintptr_t)77UL) == 0);

    assert(ptrace(PTRACE_CONT, child, NULL, NULL) == 0);
    assert(waitpid(child, &status, 0) == child);
    assert(WIFEXITED(status) && WEXITSTATUS(status) == 77);
    printf("SYS_CAP_PTRACE_PASS\n");
}

static int sys_bpf(int cmd, union bpf_attr *attr, unsigned int size) {
    return (int)syscall(__NR_bpf, cmd, attr, size);
}

static void test_ebpf(void) {
    union bpf_attr attr;
    memset(&attr, 0, sizeof(attr));
    attr.map_type = BPF_MAP_TYPE_ARRAY;
    attr.key_size = sizeof(uint32_t);
    attr.value_size = sizeof(uint64_t);
    attr.max_entries = 4;
    int map_fd = sys_bpf(BPF_MAP_CREATE, &attr, sizeof(attr));
    if (map_fd < 0) {
        fprintf(stderr, "BPF_MAP_CREATE failed errno=%d (%s)\n", errno, strerror(errno));
        assert(map_fd >= 0);
    }

    uint32_t key = 2;
    uint64_t val = 0xCAFEBABE12345678ULL;
    memset(&attr, 0, sizeof(attr));
    attr.map_fd = (uint32_t)map_fd;
    attr.key = (uint64_t)(uintptr_t)&key;
    attr.value = (uint64_t)(uintptr_t)&val;
    assert(sys_bpf(BPF_MAP_UPDATE_ELEM, &attr, sizeof(attr)) == 0);

    uint64_t out_val = 0;
    memset(&attr, 0, sizeof(attr));
    attr.map_fd = (uint32_t)map_fd;
    attr.key = (uint64_t)(uintptr_t)&key;
    attr.value = (uint64_t)(uintptr_t)&out_val;
    assert(sys_bpf(BPF_MAP_LOOKUP_ELEM, &attr, sizeof(attr)) == 0);
    assert(out_val == val);
    close(map_fd);

    /* Minimal cBPF/eBPF socket filter: r0 = 0xFFFF; exit; */
    struct bpf_insn {
        uint8_t code;
        uint8_t dst_reg : 4;
        uint8_t src_reg : 4;
        int16_t off;
        int32_t imm;
    } insns[] = {
        { 0xb7 /* BPF_ALU64|BPF_MOV|BPF_K */, 0, 0, 0, 0xFFFF },
        { 0x95 /* BPF_JMP|BPF_EXIT */,        0, 0, 0, 0 },
    };
    memset(&attr, 0, sizeof(attr));
    attr.prog_type = BPF_PROG_TYPE_SOCKET_FILTER;
    attr.insn_cnt = 2;
    attr.insns = (uint64_t)(uintptr_t)insns;
    attr.license = (uint64_t)(uintptr_t)"GPL";
    int prog_fd = sys_bpf(BPF_PROG_LOAD, &attr, sizeof(attr));
    if (prog_fd < 0) {
        fprintf(stderr, "BPF_PROG_LOAD failed errno=%d (%s)\n", errno, strerror(errno));
        assert(prog_fd >= 0);
    }

    int sv[2];
    assert(socketpair(AF_UNIX, SOCK_DGRAM, 0, sv) == 0);
    assert(setsockopt(sv[1], SOL_SOCKET, SO_ATTACH_BPF, &prog_fd, sizeof(prog_fd)) == 0);
    assert(write(sv[0], "EBPF_OK", 7) == 7);
    char buf[16] = {0};
    assert(read(sv[1], buf, sizeof(buf)) == 7 && strcmp(buf, "EBPF_OK") == 0);
    close(sv[0]);
    close(sv[1]);
    close(prog_fd);
    printf("SYS_CAP_EBPF_PASS\n");
}

int main(void) {
    test_single_thread_and_signals();
    test_multithread_pthread();
    test_multiprocess_multitask();
    test_ptrace();
    test_ebpf();
    printf("SYS_CAPS_ALL_PASS\n");
    return 0;
}
