#!/usr/bin/env python3
"""Verify bootloader matrix: OpenSBI, RustSBI, U-Boot, and EDK2 UEFI (riscv64, x86_64 PE32+, aarch64)."""
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "sbi"))
from qemu_util import run_pty
import run_opensbi
import run_rustsbi


UEFI_EFI_C = r"""
typedef unsigned short CHAR16;
typedef unsigned long long UINTN;
typedef UINTN EFI_STATUS;
typedef void *EFI_HANDLE;

#ifdef __x86_64__
#define EFIAPI __attribute__((ms_abi))
#else
#define EFIAPI
#endif

typedef struct _EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL {
    void *Reset;
    EFI_STATUS (EFIAPI *OutputString)(
        struct _EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *This, CHAR16 *String);
} EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL;

typedef struct {
    char Hdr[24];
    void *GetTime;
    void *SetTime;
    void *GetWakeupTime;
    void *SetWakeupTime;
    void *SetVirtualAddressMap;
    void *ConvertPointer;
    void *GetVariable;
    void *GetNextVariableName;
    void *SetVariable;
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
} EFI_SYSTEM_TABLE;

EFI_STATUS EFIAPI efi_main(EFI_HANDLE ImageHandle, EFI_SYSTEM_TABLE *SystemTable) {
    (void)ImageHandle;
    static CHAR16 msg[] = u"UEFI_PE32PLUS_PASS\r\n";
    SystemTable->ConOut->OutputString(SystemTable->ConOut, msg);
    /* EfiResetShutdown = 2 */
    SystemTable->RuntimeServices->ResetSystem(2, 0, 0, 0);
    return 0;
}
"""


def make_fat_esp(img: pathlib.Path, files: dict[str, bytes], size_mb: int = 40) -> None:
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


def test_uefi_x64(work: pathlib.Path) -> None:
    ovmf_code = pathlib.Path("/usr/share/OVMF/OVMF_CODE_4M.fd")
    ovmf_vars_src = pathlib.Path("/usr/share/OVMF/OVMF_VARS_4M.fd")
    assert ovmf_code.exists() and ovmf_vars_src.exists(), "OVMF firmware missing"

    c_path = work / "bootx64.c"
    obj_path = work / "bootx64.o"
    efi_path = work / "BOOTX64.EFI"
    c_path.write_text(UEFI_EFI_C, encoding="utf-8")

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
    make_fat_esp(esp, {"EFI/BOOT/BOOTX64.EFI": efi_path.read_bytes()})
    vars_copy = work / "OVMF_VARS.fd"
    shutil.copy2(ovmf_vars_src, vars_copy)

    _, out = run_pty([
        "qemu-system-x86_64", "-M", "q35", "-m", "256M", "-nographic",
        "-drive", f"if=pflash,format=raw,readonly=on,file={ovmf_code}",
        "-drive", f"if=pflash,format=raw,file={vars_copy}",
        "-drive", f"format=raw,file={esp}",
    ], timeout=60)
    assert "UEFI_PE32PLUS_PASS" in out, f"UEFI x64 failed:\n{out}"
    print("[boot_matrix] UEFI_X64_PE32PLUS_PASS", flush=True)


def test_uefi_rv64(work: pathlib.Path) -> None:
    code = pathlib.Path("/usr/share/qemu-efi-riscv64/RISCV_VIRT_CODE.fd")
    vars_src = pathlib.Path("/usr/share/qemu-efi-riscv64/RISCV_VIRT_VARS.fd")
    assert code.exists() and vars_src.exists(), "qemu-efi-riscv64 missing"
    vars_copy = work / "RV64_VARS.fd"
    shutil.copy2(vars_src, vars_copy)

    esp = work / "esp_rv64.img"
    make_fat_esp(esp, {
        "startup.nsh": b"@echo -off\necho UEFI_RV64_BOOT_PASS\nreset -s\n",
    })

    _, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-m", "512M", "-nographic",
        "-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={code}",
        "-drive", f"if=pflash,format=raw,unit=1,file={vars_copy}",
        "-drive", f"format=raw,file={esp},if=none,id=esp",
        "-device", "virtio-blk-device,drive=esp",
    ], timeout=90)
    assert "UEFI_RV64_BOOT_PASS" in out, f"UEFI rv64 failed:\n{out}"
    print("[boot_matrix] UEFI_RV64_BOOT_PASS", flush=True)


def test_uefi_aa64(work: pathlib.Path) -> None:
    code = pathlib.Path("/usr/share/qemu-efi-aarch64/QEMU_EFI.fd")
    assert code.exists(), "qemu-efi-aarch64 missing"

    c_path = work / "bootaa64.c"
    obj_path = work / "bootaa64.o"
    efi_path = work / "BOOTAA64.EFI"
    c_path.write_text(UEFI_EFI_C, encoding="utf-8")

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
    make_fat_esp(esp, {"EFI/BOOT/BOOTAA64.EFI": efi_path.read_bytes()})

    _, out = run_pty([
        "qemu-system-aarch64", "-M", "virt", "-cpu", "cortex-a57", "-m", "512M", "-nographic",
        "-bios", str(code),
        "-drive", f"format=raw,file={esp},if=none,id=esp",
        "-device", "virtio-blk-device,drive=esp",
    ], timeout=90)
    assert "UEFI_PE32PLUS_PASS" in out, f"UEFI aa64 failed:\n{out}"
    print("[boot_matrix] UEFI_AA64_PE32PLUS_PASS", flush=True)


def main() -> int:
    work = ROOT / "build/boot_matrix"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    assert run_opensbi.main() == 0
    assert run_rustsbi.main() == 0
    test_uefi_x64(work)
    test_uefi_rv64(work)
    test_uefi_aa64(work)
    print("[boot_matrix] ALL_BOOT_MATRIX_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
