#!/usr/bin/env python3
"""Build and boot upstream seL4 microkernel (qemu-riscv-virt, rv64) with a real U-mode rootserver."""
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]

BOOT_S = r"""
.section .text.entry, "ax"
.global _start
_start:
    /* Save OpenSBI arguments: a0 = hartid, a1 = dtb_pa */
    mv s0, a0
    mv s1, a1

    /* Clear BSS */
    la t0, __bss_start
    la t1, __bss_end
1:  bgeu t0, t1, 2f
    sd zero, 0(t0)
    addi t0, t0, 8
    j 1b
2:
    /* Copy seL4 kernel PT_LOAD image to 0x80200000 and zero-fill BSS */
    la t0, __kernel_bin_start
    la t1, __kernel_bin_end
    li t2, 0x80200000
3:  bgeu t0, t1, 4f
    ld t3, 0(t0)
    sd t3, 0(t2)
    addi t0, t0, 8
    addi t2, t2, 8
    j 3b
4:
    li t0, 0x80200000
    li t1, 0x80200000 + KERNEL_MEMSZ
    li t2, 0x80200000 + KERNEL_FILESZ
5:  bgeu t2, t1, 6f
    sd zero, 0(t2)
    addi t2, t2, 8
    j 5b
6:
    /* Copy rootserver flat binary to 0x80400000 (page-aligned) */
    la t0, __rs_bin_start
    la t1, __rs_bin_end
    li t2, 0x80400000
7:  bgeu t0, t1, 8f
    ld t3, 0(t0)
    sd t3, 0(t2)
    addi t0, t0, 8
    addi t2, t2, 8
    j 7b
8:
    /* Set up Sv39 L2 root page table (4KB aligned) */
    la t0, boot_pt
    /* Identity map 0x80000000 -> 0x80000000 (1 GiB gigapage, idx = 2) */
    li t1, ((0x80000000 >> 12) << 10) | 0xCF
    sd t1, (2 * 8)(t0)
    /* Dynamically identity-map DTB's 1 GiB gigapage (handles -m 3G where DTB is at 0x13fe00000) */
    beqz s1, 80f
    srli t3, s1, 30
    slli t4, t3, 28
    ori t4, t4, 0xCF
    slli t3, t3, 3
    add t3, t0, t3
    sd t4, 0(t3)
80:
    /* High-canonical map 0xffffffff80000000 -> 0x80000000 (1 GiB gigapage, idx = 510) */
    li t2, (510 * 8)
    add t2, t0, t2
    sd t1, 0(t2)

    /* Enable Sv39 MMU */
    srli t0, t0, 12
    li t1, (8 << 60)
    or t0, t0, t1
    csrw satp, t0
    sfence.vma zero, zero

    /* Read DTB big-endian totalsize from dtb_pa + 4 if non-null, and copy to 0x80300000
       so reserved physical regions are strictly ascending: kernel (0x80200000) < dtb (0x80300000) < ui (0x80400000). */
    li a4, 0
    li a5, 0
    beqz s1, 9f
    lbu t0, 4(s1)
    lbu t1, 5(s1)
    lbu t2, 6(s1)
    lbu t3, 7(s1)
    slli t0, t0, 24
    slli t1, t1, 16
    slli t2, t2, 8
    or a5, t0, t1
    or a5, a5, t2
    or a5, a5, t3
    addi t4, a5, 7
    andi t4, t4, -8
    mv t0, s1
    li t1, 0x80300000
    add t2, t0, t4
85: bgeu t0, t2, 86f
    ld t3, 0(t0)
    sd t3, 0(t1)
    addi t0, t0, 8
    addi t1, t1, 8
    j 85b
86: li a4, 0x80300000
9:
    /* seL4 init_kernel arguments */
    li a0, 0x80400000                 /* ui_p_reg_start */
    li a1, 0x80400000 + RS_MEMSZ_PG   /* ui_p_reg_end */
    li a2, 0x80400000 - 0x400000      /* pv_offset */
    li a3, 0x400000                   /* v_entry */
    li a6, 0                          /* hart_id */
    li a7, 0                          /* core_id */

    li t0, KERNEL_ENTRY_VA
    jr t0

.section .data.blobs, "a"
.align 12
.global __kernel_bin_start
__kernel_bin_start:
.incbin "kernel.bin"
.align 3
.global __kernel_bin_end
__kernel_bin_end:

.align 12
.global __rs_bin_start
__rs_bin_start:
.incbin "rootserver.bin"
.align 3
.global __rs_bin_end
__rs_bin_end:

.section .bss.pt, "aw", @nobits
.align 12
boot_pt:
    .space 4096
"""

BOOT_LD = r"""
OUTPUT_ARCH(riscv)
ENTRY(_start)
SECTIONS {
    . = 0x84000000;
    .text : { *(.text.entry) *(.text*) }
    .rodata : { *(.rodata*) }
    .data : { *(.data.blobs) *(.data*) }
    . = ALIGN(4096);
    __bss_start = .;
    .bss : { *(.bss.pt) *(.bss*) *(COMMON) }
    . = ALIGN(8);
    __bss_end = .;
}
"""

RS_LD = r"""
OUTPUT_ARCH(riscv)
ENTRY(_start)
SECTIONS {
    . = 0x400000;
    .text : { *(.text.entry) *(.text*) }
    .rodata : { *(.rodata*) }
    .data : { *(.data*) }
    . = ALIGN(16);
    .bss : { *(.bss*) *(COMMON) }
    . = ALIGN(4096);
}
"""

RS_C = r"""
#include <stdint.h>

#define SYS_CALL           ((int64_t)-1)
#define SYS_NB_SEND        ((int64_t)-4)
#define SYS_NB_RECV        ((int64_t)-8)
#define SYS_DEBUG_PUTCHAR  ((int64_t)-9)

#define CAP_INIT_CNODE     2UL
#define OBJ_NOTIFICATION   3UL
#define UNTYPED_RETYPE_LBL __UNTYPED_RETYPE_LBL__
#define CNODE_MINT_LBL     __CNODE_MINT_LBL__
#define TEST_BADGE         0x5A14UL

typedef struct {
    uint64_t tag;
    uint64_t msg[120];
    uint64_t userData;
    uint64_t caps_or_badges[3];
    uint64_t receiveCNode;
    uint64_t receiveIndex;
    uint64_t receiveDepth;
} seL4_IPCBuffer;

typedef struct {
    uint64_t start;
    uint64_t end;
} seL4_SlotRegion;

typedef struct {
    uint64_t paddr;
    uint8_t sizeBits;
    uint8_t isDevice;
    uint8_t padding[6];
} seL4_UntypedDesc;

typedef struct {
    uint64_t extraLen;
    uint64_t nodeID;
    uint64_t numNodes;
    uint64_t numIOPTLevels;
    seL4_IPCBuffer *ipcBuffer;
    seL4_SlotRegion empty;
    seL4_SlotRegion sharedFrames;
    seL4_SlotRegion userImageFrames;
    seL4_SlotRegion userImagePaging;
    seL4_SlotRegion ioSpaceCaps;
    seL4_SlotRegion extraBIPages;
    uint64_t initThreadCNodeSizeBits;
    uint64_t initThreadDomain;
    seL4_SlotRegion untyped;
    seL4_UntypedDesc untypedList[230];
} seL4_BootInfo;

static inline uint64_t msg_info_ex(uint64_t label, uint64_t extra_caps, uint64_t length) {
    return (label << 12) | ((extra_caps & 3UL) << 7) | (length & 0x7fUL);
}

static inline void sel4_putchar(char c) {
    register uint64_t a0 asm("a0") = (uint64_t)(uint8_t)c;
    register uint64_t a7 asm("a7") = (uint64_t)SYS_DEBUG_PUTCHAR;
    asm volatile("ecall" : "+r"(a0) : "r"(a7) : "memory");
}

static void sel4_puts(const char *s) {
    while (*s) sel4_putchar(*s++);
}

static inline uint64_t sel4_call_6(uint64_t cap, uint64_t info,
                                   uint64_t m0, uint64_t m1, uint64_t m2, uint64_t m3,
                                   seL4_IPCBuffer *ipc) {
    ipc->msg[0] = m0;
    ipc->msg[1] = m1;
    ipc->msg[2] = m2;
    ipc->msg[3] = m3;
    register uint64_t a0 asm("a0") = cap;
    register uint64_t a1 asm("a1") = info;
    register uint64_t a2 asm("a2") = m0;
    register uint64_t a3 asm("a3") = m1;
    register uint64_t a4 asm("a4") = m2;
    register uint64_t a5 asm("a5") = m3;
    register uint64_t a7 asm("a7") = (uint64_t)SYS_CALL;
    asm volatile("ecall"
                 : "+r"(a0), "+r"(a1), "+r"(a2), "+r"(a3), "+r"(a4), "+r"(a5)
                 : "r"(a7)
                 : "memory");
    return (a1 >> 12); /* label: 0 == seL4_NoError */
}

static inline void sel4_signal(uint64_t cap) {
    register uint64_t a0 asm("a0") = cap;
    register uint64_t a1 asm("a1") = 0;
    register uint64_t a7 asm("a7") = (uint64_t)SYS_NB_SEND;
    asm volatile("ecall" : "+r"(a0), "+r"(a1) : "r"(a7) : "memory");
}

static inline uint64_t sel4_poll(uint64_t cap, uint64_t *out_badge) {
    register uint64_t a0 asm("a0") = cap;
    register uint64_t a1 asm("a1") = 0;
    register uint64_t a7 asm("a7") = (uint64_t)SYS_NB_RECV;
    asm volatile("ecall" : "+r"(a0), "+r"(a1) : "r"(a7) : "memory");
    *out_badge = a0;
    return a1;
}

uint8_t rs_stack[8192] __attribute__((aligned(16), used));

void rs_main(seL4_BootInfo *bi) {
    if (!bi || bi->numNodes != 1 || bi->empty.start + 1 >= bi->empty.end || bi->untyped.start >= bi->untyped.end) {
        sel4_puts("SEL4_BOOTINFO_FAIL\n");
        while (1) {}
    }

    uint64_t ut_cap = 0;
    uint64_t n = bi->untyped.end - bi->untyped.start;
    for (uint64_t i = 0; i < n; i++) {
        if (bi->untypedList[i].isDevice == 0 && bi->untypedList[i].sizeBits >= 12) {
            ut_cap = bi->untyped.start + i;
            break;
        }
    }
    if (!ut_cap) {
        sel4_puts("SEL4_NO_UNTYPED\n");
        while (1) {}
    }

    uint64_t ntfn_slot = bi->empty.start;
    uint64_t badged_slot = bi->empty.start + 1;

    /* Untyped_Retype: extraCaps[0]=root CNode, mr0=type, mr1=size_bits, mr2=node_index, mr3=node_depth, mr4=node_offset, mr5=num_objects */
    bi->ipcBuffer->caps_or_badges[0] = CAP_INIT_CNODE;
    bi->ipcBuffer->msg[4] = ntfn_slot;
    bi->ipcBuffer->msg[5] = 1;
    uint64_t err = sel4_call_6(
        ut_cap,
        msg_info_ex(UNTYPED_RETYPE_LBL, 1, 6),
        OBJ_NOTIFICATION,
        0,
        0,
        0,
        bi->ipcBuffer
    );
    if (err != 0) {
        sel4_puts("SEL4_RETYPE_FAIL\n");
        while (1) {}
    }

    /* CNode_Mint: mint a badged Notification cap (badge = TEST_BADGE) */
    bi->ipcBuffer->caps_or_badges[0] = CAP_INIT_CNODE;
    bi->ipcBuffer->msg[4] = 0xFUL; /* seL4_AllRights */
    bi->ipcBuffer->msg[5] = TEST_BADGE;
    err = sel4_call_6(
        CAP_INIT_CNODE,
        msg_info_ex(CNODE_MINT_LBL, 1, 6),
        badged_slot,
        64,
        ntfn_slot,
        64,
        bi->ipcBuffer
    );
    if (err != 0) {
        sel4_puts("SEL4_MINT_FAIL\n");
        while (1) {}
    }

    sel4_signal(badged_slot);
    uint64_t badge = 0;
    (void)sel4_poll(ntfn_slot, &badge);
    if (badge != TEST_BADGE) {
        sel4_puts("SEL4_BADGE_FAIL\n");
        while (1) {}
    }

    sel4_puts("SEL4_MICROKERNEL_PASS\n");
    while (1) {}
}

void __attribute__((naked, section(".text.entry"))) _start(void) {
    asm volatile(
        "la sp, rs_stack\n"
        "li t0, 8192\n"
        "add sp, sp, t0\n"
        "jal rs_main\n"
        "1: j 1b\n"
    );
}
"""


def parse_invocation_label(inv_h: pathlib.Path, gen_cfg: pathlib.Path, name: str) -> int:
    txt = subprocess.check_output(
        ["riscv64-unknown-elf-cpp", "-P", "-imacros", str(gen_cfg), str(inv_h)],
        text=True,
    )
    m = re.search(r"enum\s+invocation_label\s*\{([^}]+)\}", txt)
    if not m:
        raise RuntimeError(f"Could not find invocation_label enum in {inv_h}")
    val = 0
    for raw in m.group(1).splitlines():
        line = raw.split("/*")[0].split("//")[0].strip().rstrip(",")
        if not line:
            continue
        if "=" in line:
            k, v = [x.strip() for x in line.split("=", 1)]
            if v.isdigit():
                val = int(v)
        else:
            k = line
        if k == name:
            return val
        val += 1
    raise RuntimeError(f"Invocation label {name} not found in {inv_h}")


def extract_pt_load(elf_path: pathlib.Path) -> tuple[int, int, int, bytes]:
    data = elf_path.read_bytes()
    if data[:4] != b"\x7fELF" or data[4] != 2:
        raise RuntimeError(f"{elf_path} is not a 64-bit ELF")
    e_entry = struct.unpack_from("<Q", data, 24)[0]
    e_phoff = struct.unpack_from("<Q", data, 32)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", data, 54)
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        p_type, _p_flags, p_offset, _p_vaddr, _p_paddr, p_filesz, p_memsz, _p_align = struct.unpack_from("<IIQQQQQQ", data, off)
        if p_type == 1:  # PT_LOAD
            return e_entry, p_filesz, p_memsz, data[p_offset:p_offset + p_filesz]
    raise RuntimeError(f"No PT_LOAD segment in {elf_path}")


def main() -> int:
    cache_root = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
    sel4_src = cache_root / "seL4"
    sel4_tools = cache_root / "seL4_tools"
    sel4_build = cache_root / "seL4_build"

    if not (sel4_src / "gcc.cmake").exists():
        shutil.rmtree(sel4_src, ignore_errors=True)
        sel4_src.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--depth=1", "https://github.com/seL4/seL4.git", str(sel4_src)], check=True)
    if not sel4_tools.exists():
        shutil.rmtree(sel4_tools, ignore_errors=True)
        subprocess.run(["git", "clone", "--depth=1", "https://github.com/seL4/seL4_tools.git", str(sel4_tools)], check=True)

    if not (sel4_build / "kernel.elf").exists():
        shutil.rmtree(sel4_build, ignore_errors=True)
        sel4_build.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "cmake", "-G", "Ninja",
            f"-DCMAKE_TOOLCHAIN_FILE={sel4_src / 'gcc.cmake'}",
            "-DCROSS_COMPILER_PREFIX=riscv64-unknown-elf-",
            "-DKernelArch=riscv",
            "-DKernelSel4Arch=riscv64",
            "-DKernelPlatform=qemu-riscv-virt",
            "-DKernelVerificationBuild=OFF",
            "-DKernelPrinting=ON",
            "-DKernelDebugBuild=ON",
            str(sel4_src),
        ], cwd=sel4_build, check=True)
        subprocess.run(["ninja", "kernel.elf"], cwd=sel4_build, check=True)

    inv_h = sel4_build / "gen_headers/api/invocation.h"
    gen_cfg = sel4_build / "gen_config/kernel/gen_config.h"
    untyped_lbl = parse_invocation_label(inv_h, gen_cfg, "UntypedRetype")
    cnode_mint_lbl = parse_invocation_label(inv_h, gen_cfg, "CNodeMint")
    entry_va, k_filesz, k_memsz, k_bytes = extract_pt_load(sel4_build / "kernel.elf")

    work = ROOT / "build/sel4"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    # Pad kernel.bin to 8-byte alignment
    pad_k = (-len(k_bytes)) % 8
    (work / "kernel.bin").write_bytes(k_bytes + b"\x00" * pad_k)
    k_filesz_aligned = len(k_bytes) + pad_k
    k_memsz_aligned = (k_memsz + 7) & ~7

    # Compile U-mode rootserver
    (work / "rs.ld").write_text(RS_LD, encoding="utf-8", newline="\n")
    rs_src = RS_C.replace("__UNTYPED_RETYPE_LBL__", str(untyped_lbl)).replace("__CNODE_MINT_LBL__", str(cnode_mint_lbl))
    (work / "rs.c").write_text(rs_src, encoding="utf-8", newline="\n")
    subprocess.run([
        "riscv64-unknown-elf-gcc",
        "-march=rv64imac_zicsr", "-mabi=lp64",
        "-Os", "-ffreestanding", "-nostdlib", "-fno-pic", "-fno-pie", "-mcmodel=medany",
        "-T", str(work / "rs.ld"),
        str(work / "rs.c"),
        "-o", str(work / "rootserver.elf"),
    ], check=True)
    subprocess.run([
        "riscv64-unknown-elf-objcopy", "-O", "binary",
        str(work / "rootserver.elf"), str(work / "rootserver.bin"),
    ], check=True)
    _rs_va, _rs_filesz, rs_memsz, rs_bytes = extract_pt_load(work / "rootserver.elf")
    rs_memsz_pg = (rs_memsz + 4095) & ~4095
    (work / "rootserver.bin").write_bytes(rs_bytes + b"\x00" * (rs_memsz_pg - len(rs_bytes)))

    # Compile S-mode Sv39 trampoline embedding kernel.bin + rootserver.bin
    boot_s = (
        BOOT_S
        .replace("KERNEL_FILESZ", f"0x{k_filesz_aligned:x}")
        .replace("KERNEL_MEMSZ", f"0x{k_memsz_aligned:x}")
        .replace("RS_MEMSZ_PG", f"0x{rs_memsz_pg:x}")
        .replace("KERNEL_ENTRY_VA", f"0x{entry_va:x}")
    )
    (work / "boot.ld").write_text(BOOT_LD, encoding="utf-8", newline="\n")
    (work / "boot.S").write_text(boot_s, encoding="utf-8", newline="\n")
    subprocess.run([
        "riscv64-unknown-elf-gcc",
        "-march=rv64imac_zicsr", "-mabi=lp64",
        "-ffreestanding", "-nostdlib", "-fno-pic", "-fno-pie", "-mcmodel=medany",
        "-T", str(work / "boot.ld"),
        str(work / "boot.S"),
        "-o", str(work / "sel4_boot.elf"),
    ], cwd=work, check=True)

    proc = subprocess.Popen(
        [
            "qemu-system-riscv64",
            "-M", "virt", "-m", "3G",
            "-nographic", "-bios", "default",
            "-kernel", str(work / "sel4_boot.elf"),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )
    out_lines = []
    passed = False
    try:
        assert proc.stdout is not None
        import select, time
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            r, _, _ = select.select([proc.stdout], [], [], 0.25)
            if r:
                chunk = proc.stdout.readline()
                if not chunk:
                    break
                out_lines.append(chunk)
                sys.stdout.write(chunk)
                sys.stdout.flush()
                if "SEL4_MICROKERNEL_PASS" in chunk:
                    passed = True
                    break
                if any(tag in chunk for tag in ("ERROR:", "SEL4_RETYPE_FAIL", "SEL4_MINT_FAIL", "SEL4_BADGE_FAIL", "SEL4_BOOTINFO_FAIL", "SEL4_NO_UNTYPED")):
                    break
    finally:
        proc.kill()
        proc.wait(timeout=5)

    if not passed:
        print("[seL4] FAIL", file=sys.stderr)
        return 1
    print("[seL4] SEL4_MICROKERNEL_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
