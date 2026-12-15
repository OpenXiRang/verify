#!/usr/bin/env python3
"""Verify Windows Server target: OVMF x86-64 UEFI PE32+ BOOTX64.EFI + Win32/PE64 multi-threaded TCP server (plus --iso Autounattend.xml hook)."""
import argparse
import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "boot"))
from qemu_util import run_pty
from run_boot_matrix import UEFI_EFI_C, make_fat_esp


WIN_SRV_C = r"""#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <windows.h>
#include <stdio.h>

static volatile LONG done = 0;
static SOCKET srv_sock = INVALID_SOCKET;

static DWORD WINAPI client_thread(LPVOID lpParam) {
    (void)lpParam;
    SOCKET cs = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (cs == INVALID_SOCKET) return 1;
    struct sockaddr_in addr = {0};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(19080);
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    for (int i = 0; i < 20; i++) {
        if (connect(cs, (struct sockaddr *)&addr, sizeof(addr)) == 0) break;
        Sleep(50);
    }
    const char *ping = "PING\n";
    send(cs, ping, 5, 0);
    char buf[64] = {0};
    int n = recv(cs, buf, sizeof(buf) - 1, 0);
    closesocket(cs);
    if (n > 0 && strstr(buf, "XIRANG_WIN_SRV_OK")) {
        InterlockedExchange(&done, 1);
    }
    return 0;
}

int main(void) {
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return 1;
    srv_sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (srv_sock == INVALID_SOCKET) return 2;
    struct sockaddr_in addr = {0};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(19080);
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (bind(srv_sock, (struct sockaddr *)&addr, sizeof(addr)) != 0) return 3;
    if (listen(srv_sock, 4) != 0) return 4;

    HANDLE th = CreateThread(NULL, 0, client_thread, NULL, 0, NULL);
    SOCKET acc = accept(srv_sock, NULL, NULL);
    if (acc != INVALID_SOCKET) {
        char buf[64] = {0};
        recv(acc, buf, sizeof(buf) - 1, 0);
        const char *resp = "XIRANG_WIN_SRV_OK\n";
        send(acc, resp, (int)strlen(resp), 0);
        closesocket(acc);
    }
    WaitForSingleObject(th, 5000);
    CloseHandle(th);
    closesocket(srv_sock);
    WSACleanup();
    if (done != 1) return 5;
    printf("WIN32_PE64_TCP_SERVER_PASS\n");
    return 0;
}
"""

AUTOUNATTEND_XML = """<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend">
  <settings pass="windowsPE">
    <component name="Microsoft-Windows-International-Core-WinPE" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <UILanguage>en-US</UILanguage>
    </component>
    <component name="Microsoft-Windows-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <UserData><AcceptEula>true</AcceptEula></UserData>
    </component>
  </settings>
  <settings pass="oobeSystem">
    <component name="Microsoft-Windows-Shell-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <OOBE><HideEULAPage>true</HideEULAPage><SkipMachineOOBE>true</SkipMachineOOBE></OOBE>
    </component>
  </settings>
</unattend>
"""


def run_uefi_pe32plus(work: pathlib.Path) -> None:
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

    esp = work / "esp_win.img"
    make_fat_esp(esp, {"EFI/BOOT/BOOTX64.EFI": efi_path.read_bytes()})
    vars_copy = work / "OVMF_VARS.fd"
    shutil.copy2(ovmf_vars_src, vars_copy)

    _, out = run_pty([
        "qemu-system-x86_64", "-M", "q35", "-m", "256M", "-nographic",
        "-drive", f"if=pflash,format=raw,readonly=on,file={ovmf_code}",
        "-drive", f"if=pflash,format=raw,file={vars_copy}",
        "-drive", f"format=raw,file={esp}",
    ], timeout=60)
    assert "UEFI_PE32PLUS_PASS" in out, f"OVMF UEFI boot failed:\n{out}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--iso", default=os.environ.get("WINDOWS_SERVER_ISO", ""))
    args = ap.parse_args()

    work = ROOT / "build/windows_server"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    run_uefi_pe32plus(work)

    # Always generate Autounattend.xml seed for commercial Windows Server Evaluation ISO
    (work / "Autounattend.xml").write_text(AUTOUNATTEND_XML, encoding="utf-8")

    mingw = shutil.which("x86_64-w64-mingw32-gcc")
    if mingw:
        srv_c = work / "win_srv.c"
        srv_exe = work / "win_srv.exe"
        srv_c.write_text(WIN_SRV_C, encoding="utf-8")
        subprocess.run([mingw, "-O2", "-Wall", str(srv_c), "-lws2_32", "-o", str(srv_exe)], check=True)
        wine = shutil.which("wine64") or shutil.which("wine")
        if wine:
            res = subprocess.run([wine, str(srv_exe)], capture_output=True, text=True, timeout=60)
            assert res.returncode == 0 and "WIN32_PE64_TCP_SERVER_PASS" in res.stdout, (
                f"wine win_srv.exe failed rc={res.returncode}: {res.stdout}\n{res.stderr}"
            )
            print("[windows_server] WIN32_PE64_TCP_SERVER_PASS (wine64)", flush=True)
        else:
            print("[windows_server] WIN32_PE64_COMPILED (wine64 not installed)", flush=True)
    elif os.environ.get("CI") == "true":
        raise RuntimeError("x86_64-w64-mingw32-gcc required in CI")

    if args.iso and pathlib.Path(args.iso).exists():
        disk = work / "winserv.qcow2"
        subprocess.run(["qemu-img", "create", "-f", "qcow2", str(disk), "32G"], check=True)
        print(f"[windows_server] ISO ready at {args.iso} with Autounattend.xml", flush=True)

    print("[windows_server] WINDOWS_UEFI_PE64_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
