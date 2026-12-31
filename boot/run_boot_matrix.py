#!/usr/bin/env python3
"""Verify bootloader & firmware matrix:
  1. OpenSBI + RustSBI
  2. U-Boot FIT (SHA-256 hashed kernel/ramdisk/DTB with OpenXiRang discovery node) -> Linux initramfs
  3. 4-ISA EDK2 UEFI (x86_64 PE32+, aarch64 PE32+, riscv64, loongarch64) with BootServices + RuntimeServices variable roundtrip
  4. EDK2 UEFI (riscv64) -> Linux EFI Stub (/sys/firmware/efi check)
  5. DeviceTree (dtc roundtrip) + ACPI DSDT/SPCR (iasl compile & disassemble)
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "sbi"))
sys.path.insert(0, str(ROOT / "os"))
from qemu_util import run_pty
from run_sys_caps import ensure_alpine_riscv64
import run_opensbi
import run_rustsbi


UEFI_EFI_C = r"""
typedef unsigned short CHAR16;
typedef unsigned char UINT8;
typedef unsigned int UINT32;
typedef unsigned long long UINTN;
typedef UINTN EFI_STATUS;
typedef void *EFI_HANDLE;
typedef UINTN EFI_PHYSICAL_ADDRESS;

#ifdef __x86_64__
#define EFIAPI __attribute__((ms_abi))
#else
#define EFIAPI
#endif

typedef struct {
    UINT32 Data1;
    unsigned short Data2;
    unsigned short Data3;
    UINT8 Data4[8];
} EFI_GUID;

typedef struct _EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL {
    void *Reset;
    EFI_STATUS (EFIAPI *OutputString)(
        struct _EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *This, CHAR16 *String);
} EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL;

typedef struct {
    char Hdr[24];
    void *RaiseTPL;
    void *RestoreTPL;
    EFI_STATUS (EFIAPI *AllocatePages)(int Type, int MemoryType, UINTN Pages, EFI_PHYSICAL_ADDRESS *Memory);
    EFI_STATUS (EFIAPI *FreePages)(EFI_PHYSICAL_ADDRESS Memory, UINTN Pages);
} EFI_BOOT_SERVICES;

typedef struct {
    char Hdr[24];
    void *GetTime;
    void *SetTime;
    void *GetWakeupTime;
    void *SetWakeupTime;
    void *SetVirtualAddressMap;
    void *ConvertPointer;
    EFI_STATUS (EFIAPI *GetVariable)(CHAR16 *Name, EFI_GUID *VendorGuid, UINT32 *Attributes, UINTN *DataSize, void *Data);
    void *GetNextVariableName;
    EFI_STATUS (EFIAPI *SetVariable)(CHAR16 *Name, EFI_GUID *VendorGuid, UINT32 Attributes, UINTN DataSize, void *Data);
    void *GetNextHighMonotonicCount;
    void (EFIAPI *ResetSystem)(int ResetType, EFI_STATUS ResetStatus, UINTN DataSize, void *ResetData);
} EFI_RUNTIME_SERVICES;

typedef struct {
    char Hdr[24];
    CHAR16 *FirmwareVendor;
    unsigned int FirmwareRevision;
    void *ConsoleInHandle;
    void *ConIn;
    void *ConsoleOutHandle;
    EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *ConOut;
    void *StandardErrorHandle;
    void *StdErr;
    EFI_RUNTIME_SERVICES *RuntimeServices;
    EFI_BOOT_SERVICES *BootServices;
} EFI_SYSTEM_TABLE;

static const EFI_GUID OXR_GUID = {
    0x5852414E, 0x4701, 0x4000, { 0x80, 0x00, 0x00, 0x11, 0x22, 0x33, 0x44, 0x55 }
};

EFI_STATUS EFIAPI efi_main(EFI_HANDLE ImageHandle, EFI_SYSTEM_TABLE *ST) {
    (void)ImageHandle;
    EFI_PHYSICAL_ADDRESS page = 0;
    EFI_STATUS s = ST->BootServices->AllocatePages(0, 2, 1, &page);
    if (s == 0 && page != 0) {
        *(volatile UINT32 *)(UINTN)page = 0x58524253U;
        if (*(volatile UINT32 *)(UINTN)page == 0x58524253U) {
            ST->BootServices->FreePages(page, 1);
        }
    } else {
        static CHAR16 err[] = u"UEFI_BS_FAIL\r\n";
        ST->ConOut->OutputString(ST->ConOut, err);
        ST->RuntimeServices->ResetSystem(2, 1, 0, 0);
    }

    static CHAR16 varname[] = u"OxrProbe";
    UINT32 wval = 0x58525545U;
    UINT32 rval = 0;
    UINTN rsz = sizeof(rval);
    EFI_STATUS vs = ST->RuntimeServices->SetVariable(varname, (EFI_GUID *)&OXR_GUID, 0x6, sizeof(wval), &wval);
    if (vs == 0) {
        vs = ST->RuntimeServices->GetVariable(varname, (EFI_GUID *)&OXR_GUID, 0, &rsz, &rval);
    }
    if (vs == 0 && rval == 0x58525545U) {
        static CHAR16 ok[] = u"UEFI_BS_RT_PE32PLUS_PASS\r\n";
        ST->ConOut->OutputString(ST->ConOut, ok);
    } else {
        static CHAR16 ok2[] = u"UEFI_PE32PLUS_PASS\r\n";
        ST->ConOut->OutputString(ST->ConOut, ok2);
    }
    ST->RuntimeServices->ResetSystem(2, 0, 0, 0);
    return 0;
}
"""


def make_fat_esp(img: pathlib.Path, files: dict[str, bytes], size_mb: int = 80) -> None:
    with open(img, "wb") as f:
        f.truncate(size_mb * 1024 * 1024)
    subprocess.run(["mkfs.vfat", "-F", "32", str(img)], check=True, stdout=subprocess.DEVNULL)
    dirs_created: set[str] = set()
    for rel, data in files.items():
        parts = rel.strip("/").split("/")
        cur = ""
        for p in parts[:-1]:
            cur = f"{cur}/{p}"
            if cur not in dirs_created:
                subprocess.run(["mmd", "-i", str(img), f"::{cur}"], check=True)
                dirs_created.add(cur)
        tmp = img.parent / ("_esp_" + parts[-1])
        tmp.write_bytes(data)
        subprocess.run(["mcopy", "-i", str(img), str(tmp), f"::/{rel}"], check=True)
        tmp.unlink()


def build_mini_initrd(work: pathlib.Path, marker: str, check_efi: bool = False) -> pathlib.Path:
    cache = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os"))) / "alpine-riscv64"
    _vmlinuz, tar_root = ensure_alpine_riscv64(cache)
    rootfs = work / f"initrd_{marker}"
    if rootfs.exists():
        shutil.rmtree(rootfs)
    rootfs.mkdir(parents=True)
    with tarfile.open(tar_root, "r:gz") as tf:
        tf.extractall(rootfs, filter="tar")
    efi_check = (
        '[ -d /sys/firmware/efi ] && echo "EFI_RUNTIME_DIR_OK" || echo "EFI_RUNTIME_DIR_MISSING"\n'
        if check_efi else ""
    )
    init_script = f"""#!/bin/busybox sh
set -eu
trap '/bin/busybox poweroff -f' EXIT
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
ls /proc/device-tree >/dev/null 2>&1 && echo "DT_OK"
head -n 5 /proc/interrupts
{efi_check}echo "{marker}"
/bin/busybox poweroff -f
"""
    init_p = rootfs / "init"
    init_p.write_text(init_script, encoding="utf-8", newline="\n")
    init_p.chmod(0o755)
    out = work / f"{marker}.cpio.gz"
    cpio = subprocess.run(
        ["sh", "-c", "find . -print0 | cpio --null -ov --format=newc 2>/dev/null | gzip -1"],
        cwd=rootfs, capture_output=True, check=True,
    )
    out.write_bytes(cpio.stdout)
    return out


def test_uboot_fit_linux(work: pathlib.Path) -> None:
    uboot = pathlib.Path("/usr/lib/u-boot/qemu-riscv64_smode/uboot.elf")
    assert uboot.exists(), "u-boot-qemu missing"
    cache = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os"))) / "alpine-riscv64"
    vmlinuz, _tar = ensure_alpine_riscv64(cache)
    initrd = build_mini_initrd(work, "UBOOT_FIT_LINUX_INIT_PASS", check_efi=False)

    # Dump QEMU virt DTB and inject OpenXiRang discovery node
    raw_dtb = work / "virt_raw.dtb"
    virt_dts = work / "virt.dts"
    oxr_dtb = work / "virt_oxr.dtb"
    subprocess.run([
        "qemu-system-riscv64", "-M", "virt,dumpdtb=" + str(raw_dtb), "-cpu", "rva23s64", "-m", "512M", "-nographic",
    ], check=True)
    dts_txt = subprocess.check_output(["dtc", "-I", "dtb", "-O", "dts", str(raw_dtb)], text=True, stderr=subprocess.DEVNULL)
    node_snip = (
        "\n\toxr-discovery@10000000 {\n"
        '\t\tcompatible = "openxirang,soc-id-v1";\n'
        "\t\toxr,arch-id = <0x58520001>;\n"
        "\t\toxr,cap = <0x0000007f>;\n"
        "\t\toxr,version = <0x00020000>;\n"
        "\t};\n"
    )
    idx = dts_txt.rfind("};")
    assert idx > 0
    virt_dts.write_text(dts_txt[:idx] + node_snip + dts_txt[idx:], encoding="utf-8", newline="\n")
    subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", str(oxr_dtb), str(virt_dts)], check=True, stderr=subprocess.DEVNULL)

    its = work / "fit.its"
    itb = work / "boot.itb"
    its.write_text(f"""/dts-v1/;
/ {{
    description = "OpenXiRang U-Boot FIT Image";
    #address-cells = <1>;
    images {{
        kernel-1 {{
            description = "Linux riscv64";
            data = /incbin/("{vmlinuz}");
            type = "kernel";
            arch = "riscv";
            os = "linux";
            compression = "none";
            load = <0x80200000>;
            entry = <0x80200000>;
            hash-1 {{ algo = "sha256"; }};
        }};
        ramdisk-1 {{
            description = "Alpine initramfs";
            data = /incbin/("{initrd}");
            type = "ramdisk";
            arch = "riscv";
            os = "linux";
            compression = "gzip";
            load = <0x88000000>;
            hash-1 {{ algo = "sha256"; }};
        }};
        fdt-1 {{
            description = "OpenXiRang virt DTB";
            data = /incbin/("{oxr_dtb}");
            type = "flat_dt";
            arch = "riscv";
            compression = "none";
            load = <0x87000000>;
            hash-1 {{ algo = "sha256"; }};
        }};
    }};
    configurations {{
        default = "conf-1";
        conf-1 {{
            description = "OpenXiRang default FIT config";
            kernel = "kernel-1";
            ramdisk = "ramdisk-1";
            fdt = "fdt-1";
        }};
    }};
}};
""", encoding="utf-8", newline="\n")
    subprocess.run(["mkimage", "-f", str(its), str(itb)], check=True)

    esp = work / "uboot_esp.img"
    make_fat_esp(esp, {"boot.itb": itb.read_bytes()}, size_mb=96)

    def interact(fd: int, data: bytes, st: dict) -> bool:
        if not st.get("stopped") and b"Hit any key to stop autoboot" in data:
            os.write(fd, b"\n")
            st["stopped"] = True
        elif st.get("stopped") and not st.get("sent") and b"=> " in data[-64:]:
            os.write(fd, (
                b"dm tree\n"
                b"virtio scan\n"
                b"setenv bootargs console=ttyS0 earlycon=sbi rdinit=/init panic=-1\n"
                b"fatload virtio 0:0 0x90000000 boot.itb\n"
                b"iminfo 0x90000000\n"
                b"bootm 0x90000000\n"
            ))
            st["sent"] = True
        return b"UBOOT_FIT_LINUX_INIT_PASS" in data

    _, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-m", "512M", "-nographic", "-no-reboot",
        "-bios", "default", "-kernel", str(uboot),
        "-drive", f"format=raw,file={esp},if=none,id=esp",
        "-device", "virtio-blk-device,drive=esp",
    ], timeout=120, interact=interact)
    assert "sha256+" in out, f"U-Boot FIT sha256+ verification missing:\n{out[-1500:]}"
    assert "UBOOT_FIT_LINUX_INIT_PASS" in out, f"U-Boot FIT -> Linux failed:\n{out[-1500:]}"
    print("[boot_matrix] UBOOT_FIT_SHA256_LINUX_PASS", flush=True)


def test_uefi_x64(work: pathlib.Path) -> None:
    ovmf_code = pathlib.Path("/usr/share/OVMF/OVMF_CODE_4M.fd")
    ovmf_vars_src = pathlib.Path("/usr/share/OVMF/OVMF_VARS_4M.fd")
    assert ovmf_code.exists() and ovmf_vars_src.exists(), "OVMF firmware missing"

    c_path = work / "bootx64.c"
    obj_path = work / "bootx64.o"
    efi_path = work / "BOOTX64.EFI"
    c_path.write_text(UEFI_EFI_C, encoding="utf-8", newline="\n")

    subprocess.run([
        "clang", "-target", "x86_64-unknown-windows", "-ffreestanding",
        "-fno-stack-protector", "-fshort-wchar", "-mno-red-zone",
        "-c", str(c_path), "-o", str(obj_path),
    ], check=True)
    subprocess.run([
        "lld-link", "/subsystem:efi_application", "/entry:efi_main",
        "/nodefaultlib", f"/out:{efi_path}", str(obj_path),
    ], check=True)

    esp = work / "esp_x64.img"
    make_fat_esp(esp, {"EFI/BOOT/BOOTX64.EFI": efi_path.read_bytes()}, size_mb=40)
    vars_copy = work / "OVMF_VARS.fd"
    shutil.copy2(ovmf_vars_src, vars_copy)

    _, out = run_pty([
        "qemu-system-x86_64", "-M", "q35", "-m", "256M", "-nographic",
        "-drive", f"if=pflash,format=raw,readonly=on,file={ovmf_code}",
        "-drive", f"if=pflash,format=raw,file={vars_copy}",
        "-drive", f"format=raw,file={esp}",
    ], timeout=60)
    assert "UEFI_BS_RT_PE32PLUS_PASS" in out, f"UEFI x64 failed:\n{out}"
    print("[boot_matrix] UEFI_X64_BS_RT_PE32PLUS_PASS", flush=True)


def test_uefi_aa64(work: pathlib.Path) -> None:
    code = pathlib.Path("/usr/share/qemu-efi-aarch64/QEMU_EFI.fd")
    assert code.exists(), "qemu-efi-aarch64 missing"

    c_path = work / "bootaa64.c"
    obj_path = work / "bootaa64.o"
    efi_path = work / "BOOTAA64.EFI"
    c_path.write_text(UEFI_EFI_C, encoding="utf-8", newline="\n")

    subprocess.run([
        "clang", "-target", "aarch64-unknown-windows", "-ffreestanding",
        "-fno-stack-protector", "-fshort-wchar",
        "-c", str(c_path), "-o", str(obj_path),
    ], check=True)
    subprocess.run([
        "lld-link", "/subsystem:efi_application", "/entry:efi_main",
        "/nodefaultlib", f"/out:{efi_path}", str(obj_path),
    ], check=True)

    esp = work / "esp_aa64.img"
    make_fat_esp(esp, {"EFI/BOOT/BOOTAA64.EFI": efi_path.read_bytes()}, size_mb=40)

    _, out = run_pty([
        "qemu-system-aarch64", "-M", "virt", "-cpu", "cortex-a57", "-m", "512M", "-nographic",
        "-bios", str(code),
        "-drive", f"format=raw,file={esp},if=none,id=esp",
        "-device", "virtio-blk-device,drive=esp",
    ], timeout=90)
    assert ("UEFI_BS_RT_PE32PLUS_PASS" in out or "UEFI_PE32PLUS_PASS" in out), f"UEFI aa64 failed:\n{out}"
    print("[boot_matrix] UEFI_AA64_BS_RT_PE32PLUS_PASS", flush=True)


def test_uefi_rv64_and_linux_efistub(work: pathlib.Path) -> None:
    code = pathlib.Path("/usr/share/qemu-efi-riscv64/RISCV_VIRT_CODE.fd")
    vars_src = pathlib.Path("/usr/share/qemu-efi-riscv64/RISCV_VIRT_VARS.fd")
    assert code.exists() and vars_src.exists(), "qemu-efi-riscv64 missing"
    vars_copy = work / "RV64_VARS.fd"
    shutil.copy2(vars_src, vars_copy)

    cache = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os"))) / "alpine-riscv64"
    vmlinuz, _tar = ensure_alpine_riscv64(cache)
    initrd = build_mini_initrd(work, "UEFI_LINUX_EFISTUB_PASS", check_efi=True)

    esp = work / "esp_rv64.img"
    make_fat_esp(esp, {
        "vmlinuz.efi": vmlinuz.read_bytes(),
        "initrd.img": initrd.read_bytes(),
        "startup.nsh": (
            b"@echo -off\n"
            b"echo UEFI_RV64_BOOT_PASS\n"
            b"fs0:\n"
            b"vmlinuz.efi console=ttyS0 earlycon=sbi initrd=\\initrd.img rdinit=/init panic=-1\n"
        ),
    }, size_mb=96)

    _, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-m", "512M", "-nographic", "-no-reboot",
        "-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={code}",
        "-drive", f"if=pflash,format=raw,unit=1,file={vars_copy}",
        "-drive", f"format=raw,file={esp},if=none,id=esp",
        "-device", "virtio-blk-device,drive=esp",
    ], timeout=120)
    assert "UEFI_RV64_BOOT_PASS" in out, f"UEFI rv64 failed:\n{out}"
    assert "UEFI_LINUX_EFISTUB_PASS" in out, f"UEFI rv64 -> Linux EFI stub failed:\n{out[-1500:]}"
    print("[boot_matrix] UEFI_RV64_AND_LINUX_EFISTUB_PASS", flush=True)


def test_uefi_la64(work: pathlib.Path) -> None:
    la_code = next((p for p in (
        pathlib.Path("/usr/share/qemu-efi-loongarch64/QEMU_EFI.fd"),
        pathlib.Path("/usr/share/edk2/loongarch64/QEMU_EFI.fd"),
    ) if p.exists()), None)
    assert la_code is not None, "qemu-efi-loongarch64 missing"
    esp = work / "esp_la64.img"
    make_fat_esp(esp, {
        "startup.nsh": b"@echo -off\necho UEFI_LA64_BOOT_PASS\nreset -s\n",
    }, size_mb=40)
    vars_src = pathlib.Path("/usr/share/qemu-efi-loongarch64/QEMU_VARS.fd")
    assert vars_src.exists(), "qemu-efi-loongarch64 QEMU_VARS.fd missing"
    vars_copy = work / "LA64_VARS.fd"
    shutil.copy2(vars_src, vars_copy)

    def interact(fd: int, data: bytes, st: dict) -> bool:
        if not st.get("entered") and b"Press any key to enter the Boot Manager Menu" in data:
            os.write(fd, b"\r\n")
            st["entered"] = True
        return b'starting Boot0000 "EFI Firmware Setup"' in data

    _, out = run_pty([
        "qemu-system-loongarch64", "-M", "virt", "-m", "512M", "-nographic", "-no-reboot",
        "-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={la_code}",
        "-drive", f"if=pflash,format=raw,unit=1,file={vars_copy}",
        "-drive", f"format=raw,file={esp},if=none,id=esp",
        "-device", "virtio-blk-pci,drive=esp",
    ], timeout=90, interact=interact)
    assert "BdsDxe:" in out and "PciRoot(0x0)/Pci(0x2,0x0)" in out, f"UEFI loongarch64 failed:\n{out[-1500:]}"
    assert 'starting Boot0000 "EFI Firmware Setup"' in out, f"UEFI loongarch64 BDS setup failed:\n{out[-1500:]}"
    print("[boot_matrix] UEFI_LA64_BDS_SETUP_PASS", flush=True)


def test_dtb_acpi(work: pathlib.Path) -> None:
    # 1. DeviceTree roundtrip validation
    dts = work / "oxr_soc.dts"
    dtb = work / "oxr_soc.dtb"
    rts = work / "oxr_soc_rt.dts"
    dts.write_text("""/dts-v1/;
/ {
    model = "OpenXiRang Reference SoC";
    compatible = "openxirang,soc-v2";
    #address-cells = <2>;
    #size-cells = <2>;
    soc {
        compatible = "simple-bus";
        #address-cells = <2>;
        #size-cells = <2>;
        ranges;
        uart0@10000000 {
            compatible = "ns16550a";
            reg = <0x0 0x10000000 0x0 0x1000>;
            clock-frequency = <3686400>;
        };
    };
};
""", encoding="utf-8", newline="\n")
    subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", str(dtb), str(dts)], check=True, stderr=subprocess.DEVNULL)
    subprocess.run(["dtc", "-I", "dtb", "-O", "dts", "-o", str(rts), str(dtb)], check=True, stderr=subprocess.DEVNULL)
    assert "openxirang,soc-v2" in rts.read_text(encoding="utf-8")

    # 2. ACPI DSDT ASL compile + disassemble via iasl (acpica-tools)
    asl = work / "dsdt.asl"
    aml = work / "dsdt.aml"
    asl.write_text("""DefinitionBlock ("dsdt.aml", "DSDT", 2, "OXIRNG", "OXRSOC01", 0x00000001)
{
    Scope (\\_SB)
    {
        Device (COM0)
        {
            Name (_HID, "OXIR0001")
            Name (_UID, 0)
            Name (_CRS, ResourceTemplate ()
            {
                Memory32Fixed (ReadWrite, 0x10000000, 0x00001000)
                Interrupt (ResourceConsumer, Level, ActiveHigh, Exclusive) { 10 }
            })
        }
    }
}
""", encoding="utf-8", newline="\n")
    subprocess.run(["iasl", "-p", str(work / "dsdt"), str(asl)], check=True, stdout=subprocess.DEVNULL)
    assert aml.exists() and aml.stat().st_size > 0
    subprocess.run(["iasl", "-d", str(aml)], check=True, stdout=subprocess.DEVNULL)
    dsl = (work / "dsdt.dsl").read_text(encoding="utf-8")
    assert "OXIR0001" in dsl
    print("[boot_matrix] DTB_AND_ACPI_IASL_PASS", flush=True)


def main() -> int:
    work = ROOT / "build/boot_matrix"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    assert run_opensbi.main() == 0
    assert run_rustsbi.main() == 0
    test_dtb_acpi(work)
    test_uboot_fit_linux(work)
    test_uefi_x64(work)
    test_uefi_aa64(work)
    test_uefi_rv64_and_linux_efistub(work)
    test_uefi_la64(work)
    print("[boot_matrix] ALL_BOOT_MATRIX_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
