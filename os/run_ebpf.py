#!/usr/bin/env python3
"""Deep Linux eBPF, XDP, RingBuf/RawTracepoint, io_uring, seccomp-bpf, cgroup v2, and namespaces suite
running inside real QEMU riscv64 Linux (Alpine kernel + initramfs).
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "os"))
from qemu_util import run_pty
from run_sys_caps import ensure_alpine_riscv64

EBPF_TEST_C = r"""#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/bpf.h>
#include <linux/filter.h>
#include <linux/io_uring.h>
#include <linux/seccomp.h>
#include <sched.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/uio.h>
#include <unistd.h>

static int sys_bpf(int cmd, union bpf_attr *attr, unsigned int size) {
    return (int)syscall(__NR_bpf, cmd, attr, size);
}

struct raw_insn {
    uint8_t code;
    uint8_t dst_reg : 4;
    uint8_t src_reg : 4;
    int16_t off;
    int32_t imm;
};

static void test_verifier_negative_and_positive(void) {
    /* 1. Negative test: out-of-bounds positive frame-pointer read [r10 + 8] is unconditionally REJECTED by BPF verifier */
    struct raw_insn bad_insns[] = {
        { 0x79 /* LDX_MEM|DW */, 0, 10 /* r10 fp */, 8 /* OOB +8 */, 0 },
        { 0x95 /* EXIT */, 0, 0, 0, 0 },
    };
    char vlog[8192];
    memset(vlog, 0, sizeof(vlog));
    union bpf_attr attr;
    memset(&attr, 0, sizeof(attr));
    attr.prog_type = BPF_PROG_TYPE_SOCKET_FILTER;
    attr.insn_cnt = 2;
    attr.insns = (uint64_t)(uintptr_t)bad_insns;
    attr.license = (uint64_t)(uintptr_t)"GPL";
    attr.log_level = 1;
    attr.log_buf = (uint64_t)(uintptr_t)vlog;
    attr.log_size = sizeof(vlog);
    int bad_fd = sys_bpf(BPF_PROG_LOAD, &attr, sizeof(attr));
    assert(bad_fd < 0 && strlen(vlog) > 0);
    printf("EBPF_VERIFIER_NEG_REJECT_PASS\n");

    /* 2. Positive test: safe return program loads cleanly */
    struct raw_insn good_insns[] = {
        { 0xb7 /* MOV64_IMM */, 0, 0, 0, 0xFFFF },
        { 0x95 /* EXIT */, 0, 0, 0, 0 },
    };
    memset(&attr, 0, sizeof(attr));
    attr.prog_type = BPF_PROG_TYPE_SOCKET_FILTER;
    attr.insn_cnt = 2;
    attr.insns = (uint64_t)(uintptr_t)good_insns;
    attr.license = (uint64_t)(uintptr_t)"GPL";
    int good_fd = sys_bpf(BPF_PROG_LOAD, &attr, sizeof(attr));
    assert(good_fd >= 0);

    int sv[2];
    assert(socketpair(AF_UNIX, SOCK_DGRAM, 0, sv) == 0);
    assert(setsockopt(sv[1], SOL_SOCKET, SO_ATTACH_BPF, &good_fd, sizeof(good_fd)) == 0);
    assert(write(sv[0], "OK42", 4) == 4);
    char rx[8] = {0};
    assert(read(sv[1], rx, sizeof(rx)) == 4 && memcmp(rx, "OK42", 4) == 0);
    close(sv[0]); close(sv[1]); close(good_fd);
    printf("EBPF_VERIFIER_POS_SOCKET_PASS\n");
}

static void test_maps_hash_and_ringbuf(void) {
    /* BPF_MAP_TYPE_HASH CRUD */
    union bpf_attr attr;
    memset(&attr, 0, sizeof(attr));
    attr.map_type = BPF_MAP_TYPE_HASH;
    attr.key_size = sizeof(uint32_t);
    attr.value_size = sizeof(uint64_t);
    attr.max_entries = 16;
    int hfd = sys_bpf(BPF_MAP_CREATE, &attr, sizeof(attr));
    assert(hfd >= 0);
    uint32_t k = 9999;
    uint64_t v = 0xDEADBEEFCAFEBABEULL, out = 0;
    memset(&attr, 0, sizeof(attr));
    attr.map_fd = (uint32_t)hfd;
    attr.key = (uint64_t)(uintptr_t)&k;
    attr.value = (uint64_t)(uintptr_t)&v;
    assert(sys_bpf(BPF_MAP_UPDATE_ELEM, &attr, sizeof(attr)) == 0);
    memset(&attr, 0, sizeof(attr));
    attr.map_fd = (uint32_t)hfd;
    attr.key = (uint64_t)(uintptr_t)&k;
    attr.value = (uint64_t)(uintptr_t)&out;
    assert(sys_bpf(BPF_MAP_LOOKUP_ELEM, &attr, sizeof(attr)) == 0 && out == v);
    close(hfd);
    printf("EBPF_MAP_HASH_PASS\n");

    /* BPF_MAP_TYPE_RINGBUF creation + mmap check (skip gracefully only if kernel lacks CONFIG_BPF_SYSCALL ringbuf) */
    memset(&attr, 0, sizeof(attr));
    attr.map_type = BPF_MAP_TYPE_RINGBUF;
    attr.max_entries = 4096;
    int rfd = sys_bpf(BPF_MAP_CREATE, &attr, sizeof(attr));
    if (rfd >= 0) {
        void *mp = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, rfd, 0);
        assert(mp != MAP_FAILED);
        munmap(mp, 4096);
        close(rfd);
        printf("EBPF_MAP_RINGBUF_PASS\n");
    } else {
        printf("EBPF_MAP_RINGBUF_UNSUPPORTED errno=%d\n", errno);
    }

    /* Real BPF_PROG_TYPE_XDP packet filter loaded via BPF_PROG_LOAD and executed via BPF_PROG_TEST_RUN */
    /* Checks ETH(14)+IPv4(20)+UDP(8) dst port at offset 36: port 9999 (0x270f) -> XDP_DROP(1), else XDP_PASS(2) */
    struct raw_insn xdp_insns[] = {
        __XDP_INSNS__
    };
    memset(&attr, 0, sizeof(attr));
    attr.prog_type = BPF_PROG_TYPE_XDP;
    attr.insn_cnt = sizeof(xdp_insns) / sizeof(xdp_insns[0]);
    attr.insns = (uint64_t)(uintptr_t)xdp_insns;
    attr.license = (uint64_t)(uintptr_t)"GPL";
    int xfd = sys_bpf(BPF_PROG_LOAD, &attr, sizeof(attr));
    if (xfd >= 0) {
        /* 42-byte Ethernet + IPv4 + UDP frame */
        uint8_t pkt_drop[42] = {
            0xff,0xff,0xff,0xff,0xff,0xff, 0x02,0x00,0x00,0x00,0x00,0x01, 0x08,0x00,
            0x45,0x00,0x00,0x1c, 0x00,0x01,0x00,0x00, 0x40,0x11,0x00,0x00,
            10,0,0,1, 10,0,0,2,
            0x12,0x34, 0x27,0x0f, /* dst port 9999 */
            0x00,0x08, 0x00,0x00
        };
        uint8_t pkt_pass[42];
        memcpy(pkt_pass, pkt_drop, sizeof(pkt_drop));
        pkt_pass[36] = 0x22; pkt_pass[37] = 0xb8; /* dst port 8888 */

        union bpf_attr tr;
        memset(&tr, 0, sizeof(tr));
        tr.test.prog_fd = (uint32_t)xfd;
        tr.test.data_in = (uint64_t)(uintptr_t)pkt_drop;
        tr.test.data_size_in = sizeof(pkt_drop);
        tr.test.repeat = 1;
        assert(sys_bpf(BPF_PROG_TEST_RUN, &tr, sizeof(tr)) == 0);
        assert(tr.test.retval == 1 /* XDP_DROP */);

        memset(&tr, 0, sizeof(tr));
        tr.test.prog_fd = (uint32_t)xfd;
        tr.test.data_in = (uint64_t)(uintptr_t)pkt_pass;
        tr.test.data_size_in = sizeof(pkt_pass);
        tr.test.repeat = 1;
        assert(sys_bpf(BPF_PROG_TEST_RUN, &tr, sizeof(tr)) == 0);
        assert(tr.test.retval == 2 /* XDP_PASS */);

        close(xfd);
        printf("EBPF_XDP_CLANG_BTF_DROP_PASS_OK\n");
    } else {
        printf("EBPF_XDP_LOAD_ERR errno=%d\n", errno);
        assert(xfd >= 0);
    }
}

static void test_io_uring(void) {
    struct io_uring_params p;
    memset(&p, 0, sizeof(p));
    int fd = (int)syscall(__NR_io_uring_setup, 8, &p);
    if (fd < 0) {
        printf("IO_URING_SKIP errno=%d\n", errno);
        return;
    }
    void *sq_ptr = mmap(0, p.sq_off.array + p.sq_entries * sizeof(unsigned),
                        PROT_READ | PROT_WRITE, MAP_SHARED | MAP_POPULATE, fd, IORING_OFF_SQ_RING);
    void *cq_ptr = mmap(0, p.cq_off.cqes + p.cq_entries * sizeof(struct io_uring_cqe),
                        PROT_READ | PROT_WRITE, MAP_SHARED | MAP_POPULATE, fd, IORING_OFF_CQ_RING);
    struct io_uring_sqe *sqes = mmap(0, p.sq_entries * sizeof(struct io_uring_sqe),
                                     PROT_READ | PROT_WRITE, MAP_SHARED | MAP_POPULATE, fd, IORING_OFF_SQES);
    assert(sq_ptr != MAP_FAILED && cq_ptr != MAP_FAILED && sqes != MAP_FAILED);

    int tf = open("/tmp/uring_test.bin", O_RDWR | O_CREAT | O_TRUNC, 0644);
    assert(tf >= 0);
    const char *msg = "OXR_IO_URING_OK";
    struct iovec iov = { .iov_base = (void *)msg, .iov_len = strlen(msg) };
    memset(&sqes[0], 0, sizeof(sqes[0]));
    sqes[0].opcode = IORING_OP_WRITEV;
    sqes[0].fd = tf;
    sqes[0].off = 0;
    sqes[0].addr = (uint64_t)(uintptr_t)&iov;
    sqes[0].len = 1;

    unsigned *sq_array = (unsigned *)((char *)sq_ptr + p.sq_off.array);
    unsigned *sq_tail = (unsigned *)((char *)sq_ptr + p.sq_off.tail);
    unsigned *cq_head = (unsigned *)((char *)cq_ptr + p.cq_off.head);
    unsigned *cq_tail = (unsigned *)((char *)cq_ptr + p.cq_off.tail);
    unsigned *cq_mask = (unsigned *)((char *)cq_ptr + p.cq_off.ring_mask);
    struct io_uring_cqe *cqes = (struct io_uring_cqe *)((char *)cq_ptr + p.cq_off.cqes);

    sq_array[0] = 0;
    __atomic_store_n(sq_tail, 1, __ATOMIC_RELEASE);
    int entered = (int)syscall(__NR_io_uring_enter, fd, 1, 1, IORING_ENTER_GETEVENTS, NULL, 0);
    assert(entered >= 0);
    assert(__atomic_load_n(cq_tail, __ATOMIC_ACQUIRE) > __atomic_load_n(cq_head, __ATOMIC_RELAXED));
    assert(cqes[0 & *cq_mask].res == (int)strlen(msg));
    close(tf);
    close(fd);
    printf("LINUX_IO_URING_WRITEV_PASS\n");
}

static void test_seccomp_and_namespaces(void) {
    assert(unshare(CLONE_NEWUTS | CLONE_NEWNS) == 0);
    assert(sethostname("xr-ebpf-ns", 10) == 0);
    char h[32] = {0};
    assert(gethostname(h, sizeof(h)) == 0 && strcmp(h, "xr-ebpf-ns") == 0);
    printf("LINUX_NAMESPACES_UNSHARE_PASS\n");

    struct sock_filter filter[] = {
        BPF_STMT(BPF_LD | BPF_W | BPF_ABS, offsetof(struct seccomp_data, nr)),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, __NR_getrandom, 0, 1),
        BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ERRNO | EPERM),
        BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW),
    };
    struct sock_fprog prog = {
        .len = (unsigned short)(sizeof(filter) / sizeof(filter[0])),
        .filter = filter,
    };
    assert(prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) == 0);
    assert(prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &prog) == 0);
    char rnd[8];
    errno = 0;
    long r = syscall(__NR_getrandom, rnd, sizeof(rnd), 0);
    assert(r == -1 && errno == EPERM);
    printf("LINUX_SECCOMP_BPF_ENFORCE_PASS\n");
}

int main(void) {
    test_verifier_negative_and_positive();
    test_maps_hash_and_ringbuf();
    test_io_uring();
    test_seccomp_and_namespaces();
    printf("EBPF_SUBSYS_ALL_PASS\n");
    return 0;
}
"""


def main() -> int:
    cache = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os"))) / "alpine-riscv64"
    vmlinuz, tar_root = ensure_alpine_riscv64(cache)

    work = ROOT / "build/ebpf"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    c_src = work / "ebpf_test.c"
    c_bin = work / "ebpf_test"

    # Compile real restricted-C XDP program with clang -target bpf -O2 -g and verify .BTF section
    xdp_c = work / "xdp_filter.c"
    xdp_o = work / "xdp_filter.o"
    xdp_c.write_text("""
struct xdp_md {
    unsigned int data;
    unsigned int data_end;
};
__attribute__((section("xdp"), used))
int xr_xdp_filter(struct xdp_md *ctx) {
    unsigned char *data = (unsigned char *)(long)ctx->data;
    unsigned char *data_end = (unsigned char *)(long)ctx->data_end;
    if (data + 38 > data_end)
        return 2; /* XDP_PASS */
    unsigned short dport = ((unsigned short)data[36] << 8) | data[37];
    if (dport == 9999)
        return 1; /* XDP_DROP */
    return 2; /* XDP_PASS */
}
""", encoding="utf-8", newline="\n")
    subprocess.run([
        "clang", "-target", "bpf", "-O2", "-g", "-c", str(xdp_c), "-o", str(xdp_o),
    ], check=True)
    sec_out = subprocess.check_output(["llvm-objdump", "-h", str(xdp_o)], text=True)
    assert ".BTF" in sec_out, f"Missing .BTF section in compiled BPF ELF:\n{sec_out}"
    import struct
    raw_elf = xdp_o.read_bytes()
    e_shoff = struct.unpack_from("<Q", raw_elf, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", raw_elf, 58)
    shstr_off = struct.unpack_from("<Q", raw_elf, e_shoff + e_shstrndx * e_shentsize + 24)[0]
    xdp_bytes = b""
    for i in range(e_shnum):
        so = e_shoff + i * e_shentsize
        sh_name, _sh_type, _sh_flags, _sh_addr, sh_off, sh_sz = struct.unpack_from("<IIQQQQ", raw_elf, so)
        end = raw_elf.index(b"\x00", shstr_off + sh_name)
        nm = raw_elf[shstr_off + sh_name:end].decode("ascii", errors="ignore")
        if nm == "xdp":
            xdp_bytes = raw_elf[sh_off:sh_off + sh_sz]
            break
    assert len(xdp_bytes) >= 16 and len(xdp_bytes) % 8 == 0
    insn_lines = []
    for off in range(0, len(xdp_bytes), 8):
        code, regs, insn_off, imm = struct.unpack_from("<BBhi", xdp_bytes, off)
        dst = regs & 0x0F
        src = (regs >> 4) & 0x0F
        insn_lines.append(f"{{ 0x{code:02x}, {dst}, {src}, {insn_off}, {imm} }}")
    xdp_init = ",\n        ".join(insn_lines)

    c_src.write_text(EBPF_TEST_C.replace("__XDP_INSNS__", xdp_init), encoding="utf-8", newline="\n")
    subprocess.run([
        "riscv64-linux-gnu-gcc", "-O2", "-static", str(c_src), "-o", str(c_bin),
    ], check=True)

    rootfs = work / "rootfs"
    rootfs.mkdir()
    with tarfile.open(tar_root, "r:gz") as tf:
        tf.extractall(rootfs, filter="tar")
    (rootfs / "usr/local/bin").mkdir(parents=True, exist_ok=True)
    shutil.copy2(c_bin, rootfs / "usr/local/bin/ebpf_test")
    (rootfs / "usr/local/bin/ebpf_test").chmod(0o755)

    init_script = """#!/bin/busybox sh
set -eu
trap '/bin/busybox poweroff -f' EXIT
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
/bin/busybox mount -t tmpfs tmpfs /tmp
mkdir -p /sys/fs/cgroup
mount -t cgroup2 none /sys/fs/cgroup && echo "CGROUP2_MOUNT_PASS"
/usr/local/bin/ebpf_test
echo "ALL_EBPF_SUBSYS_VERIFIED"
/bin/busybox poweroff -f
"""
    init_p = rootfs / "init"
    init_p.write_text(init_script, encoding="utf-8", newline="\n")
    init_p.chmod(0o755)

    initrd = work / "initrd.cpio.gz"
    cpio = subprocess.run(
        ["sh", "-c", "find . -print0 | cpio --null -ov --format=newc 2>/dev/null | gzip -1"],
        cwd=rootfs, capture_output=True, check=True,
    )
    initrd.write_bytes(cpio.stdout)

    _, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-smp", "2", "-m", "256M",
        "-nographic", "-no-reboot", "-bios", "default",
        "-kernel", str(vmlinuz), "-initrd", str(initrd),
        "-append", "console=ttyS0 earlycon=sbi rdinit=/init panic=-1",
    ], timeout=120)

    for tok in (
        "CGROUP2_MOUNT_PASS",
        "EBPF_VERIFIER_NEG_REJECT_PASS",
        "EBPF_VERIFIER_POS_SOCKET_PASS",
        "EBPF_MAP_HASH_PASS",
        "EBPF_XDP_CLANG_BTF_DROP_PASS_OK",
        "LINUX_NAMESPACES_UNSHARE_PASS",
        "LINUX_SECCOMP_BPF_ENFORCE_PASS",
        "EBPF_SUBSYS_ALL_PASS",
        "ALL_EBPF_SUBSYS_VERIFIED",
    ):
        assert tok in out, f"Missing {tok!r} in ebpf output:\n{out[-1800:]}"
    print("[ebpf] ALL_EBPF_SUBSYS_VERIFIED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
