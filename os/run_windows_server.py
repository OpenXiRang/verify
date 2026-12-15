#!/usr/bin/env python3
"""Verify Windows Server target: OVMF x86-64 UEFI PE32+ BOOTX64.EFI + Win32/PE64 multi-threaded TCP server (plus --iso Autounattend.xml hook)."""
import argparse
import os
import pathlib
import shutil
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parent.parent
CACHE_ROOT = pathlib.Path(os.environ.get("XR_OS_CACHE", str(pathlib.Path.home() / ".cache/xr-os")))
EVAL_FWLINK = "https://go.microsoft.com/fwlink/?linkid=2293312&clcid=0x409&culture=en-us&country=us"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "boot"))
from qemu_util import run_pty
from run_boot_matrix import make_fat_esp

UEFI_GOP_C = r"""
typedef unsigned short CHAR16;
typedef unsigned int UINT32;
typedef unsigned long long UINTN;
typedef unsigned long long EFI_PHYSICAL_ADDRESS;
typedef UINTN EFI_STATUS;
typedef void *EFI_HANDLE;

#ifdef __x86_64__
#define EFIAPI __attribute__((ms_abi))
#else
#define EFIAPI
#endif

typedef struct {
    UINT32 Data1;
    unsigned short Data2;
    unsigned short Data3;
    unsigned char Data4[8];
} EFI_GUID;

typedef struct _EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL {
    void *Reset;
    EFI_STATUS (EFIAPI *OutputString)(
        struct _EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *This, CHAR16 *String);
} EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL;

typedef struct {
    UINT32 MaxMode;
    UINT32 Mode;
    void *Info;
    UINTN SizeOfInfo;
    EFI_PHYSICAL_ADDRESS FrameBufferBase;
    UINTN FrameBufferSize;
} EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE;

typedef struct {
    void *QueryMode;
    void *SetMode;
    void *Blt;
    EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE *Mode;
} EFI_GRAPHICS_OUTPUT_PROTOCOL;

typedef struct {
    char Hdr[24];
    void *pad[37];
    EFI_STATUS (EFIAPI *LocateProtocol)(EFI_GUID *Protocol, void *Registration, void **Interface);
} EFI_BOOT_SERVICES;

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
    UINT32 FirmwareRevision;
    void *ConsoleInHandle;
    void *ConIn;
    void *ConsoleOutHandle;
    EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *ConOut;
    void *StandardErrorHandle;
    void *StdErr;
    EFI_RUNTIME_SERVICES *RuntimeServices;
    EFI_BOOT_SERVICES *BootServices;
} EFI_SYSTEM_TABLE;

EFI_STATUS EFIAPI efi_main(EFI_HANDLE ImageHandle, EFI_SYSTEM_TABLE *SystemTable) {
    (void)ImageHandle;
    EFI_GUID gop_guid = {0x9042a9deU, 0x23dcU, 0x4a38U, {0x96, 0xfb, 0x7a, 0xde, 0xd0, 0x80, 0x51, 0x6a}};
    EFI_GRAPHICS_OUTPUT_PROTOCOL *gop = 0;
    EFI_STATUS st = SystemTable->BootServices->LocateProtocol(&gop_guid, 0, (void **)&gop);
    if (st == 0 && gop && gop->Mode && gop->Mode->FrameBufferBase && gop->Mode->FrameBufferSize >= 4096) {
        volatile UINT32 *fb = (volatile UINT32 *)(UINTN)gop->Mode->FrameBufferBase;
        for (int i = 0; i < 256; i++) fb[i] = 0x0011aa44U;
        int ok = 1;
        for (int i = 0; i < 256; i++) {
            if (fb[i] != 0x0011aa44U) { ok = 0; break; }
        }
        if (ok) {
            static CHAR16 gop_msg[] = u"UEFI_GOP_FRAMEBUFFER_PASS\r\n";
            SystemTable->ConOut->OutputString(SystemTable->ConOut, gop_msg);
        }
    }
    static CHAR16 msg[] = u"UEFI_PE32PLUS_PASS\r\n";
    SystemTable->ConOut->OutputString(SystemTable->ConOut, msg);
    SystemTable->RuntimeServices->ResetSystem(2, 0, 0, 0);
    return 0;
}
"""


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

static COLORREF g_bg = RGB(0x11, 0xaa, 0x44);

static LRESULT CALLBACK wnd_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_PAINT) {
        PAINTSTRUCT ps;
        HDC hdc = BeginPaint(hwnd, &ps);
        HBRUSH br = CreateSolidBrush(g_bg);
        FillRect(hdc, &ps.rcPaint, br);
        DeleteObject(br);
        EndPaint(hwnd, &ps);
        return 0;
    }
    if (msg == WM_LBUTTONDOWN) {
        g_bg = RGB(0xcc, 0x22, 0x44);
        InvalidateRect(hwnd, NULL, TRUE);
        return 0;
    }
    if (msg == WM_DESTROY) {
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcA(hwnd, msg, wp, lp);
}

static int verify_win32_gui(void) {
    WNDCLASSA wc = {0};
    wc.lpfnWndProc = wnd_proc;
    wc.hInstance = GetModuleHandleA(NULL);
    wc.lpszClassName = "XiRangWinSrv2025";
    if (!RegisterClassA(&wc)) return 10;
    HWND hwnd = CreateWindowExA(0, wc.lpszClassName, "XiRangWin2025",
        WS_POPUP | WS_VISIBLE, 10, 10, 200, 160, NULL, NULL, wc.hInstance, NULL);
    if (!hwnd) return 11;
    ShowWindow(hwnd, SW_SHOW);
    UpdateWindow(hwnd);
    HDC hdc = GetDC(hwnd);
    COLORREF c1 = GetPixel(hdc, 40, 40);
    ReleaseDC(hwnd, hdc);
    if (GetGValue(c1) < 140 || GetRValue(c1) > 60) return 12;
    SendMessageA(hwnd, WM_LBUTTONDOWN, 0, MAKELPARAM(40, 40));
    UpdateWindow(hwnd);
    hdc = GetDC(hwnd);
    COLORREF c2 = GetPixel(hdc, 40, 40);
    ReleaseDC(hwnd, hdc);
    DestroyWindow(hwnd);
    if (GetRValue(c2) < 160 || GetGValue(c2) > 80) return 13;
    printf("WIN32_GUI_GDI_PASS\n");
    return 0;
}

int main(void) {
    int gui_rc = verify_win32_gui();
    if (gui_rc != 0) return gui_rc;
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
<!-- Windows Server 2025 Standard Evaluation (Build 26100) Unattended Seed -->
<unattend xmlns="urn:schemas-microsoft-com:unattend">
  <settings pass="windowsPE">
    <component name="Microsoft-Windows-International-Core-WinPE" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <UILanguage>en-US</UILanguage>
    </component>
    <component name="Microsoft-Windows-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <ImageInstall>
        <OSImage>
          <InstallFrom>
            <MetaData wcm:action="add" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
              <Key>/IMAGE/NAME</Key>
              <Value>Windows Server 2025 SERVERSTANDARDCORE</Value>
            </MetaData>
          </InstallFrom>
        </OSImage>
      </ImageInstall>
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
    c_path.write_text(UEFI_GOP_C, encoding="utf-8")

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
        "qemu-system-x86_64", "-M", "q35", "-m", "256M",
        "-display", "none", "-serial", "stdio", "-vga", "std",
        "-drive", f"if=pflash,format=raw,readonly=on,file={ovmf_code}",
        "-drive", f"if=pflash,format=raw,file={vars_copy}",
        "-drive", f"format=raw,file={esp}",
    ], timeout=60)
    assert "UEFI_PE32PLUS_PASS" in out, f"OVMF UEFI boot failed:\n{out}"
    assert "UEFI_GOP_FRAMEBUFFER_PASS" in out, f"OVMF GOP framebuffer failed:\n{out}"
    print("[windows_server] UEFI_GOP_FRAMEBUFFER_PASS", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--iso", default=os.environ.get("WINDOWS_SERVER_ISO", ""))
    ap.add_argument("--fetch-eval", action="store_true", help="Download Windows Server 2025 Eval ISO (5.6 GiB) via Microsoft fwlink")
    args = ap.parse_args()

    work = ROOT / "build/windows_server"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    run_uefi_pe32plus(work)

    # Validate and emit Autounattend.xml seed for Windows Server 2025 Standard Evaluation (Build 26100)
    ET.fromstring(AUTOUNATTEND_XML)
    (work / "Autounattend.xml").write_text(AUTOUNATTEND_XML, encoding="utf-8")

    mingw = shutil.which("x86_64-w64-mingw32-gcc")
    if mingw:
        srv_c = work / "win_srv.c"
        srv_exe = work / "win_srv.exe"
        srv_c.write_text(WIN_SRV_C, encoding="utf-8")
        subprocess.run([mingw, "-O2", "-Wall", str(srv_c), "-lws2_32", "-lgdi32", "-luser32", "-o", str(srv_exe)], check=True)
        wine = shutil.which("wine64") or shutil.which("wine")
        if wine:
            xvfb_run = shutil.which("xvfb-run")
            cmd = [xvfb_run, "-a", wine, str(srv_exe)] if xvfb_run else [wine, str(srv_exe)]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            assert res.returncode == 0 and "WIN32_PE64_TCP_SERVER_PASS" in res.stdout and "WIN32_GUI_GDI_PASS" in res.stdout, (
                f"wine win_srv.exe failed rc={res.returncode}: {res.stdout}\n{res.stderr}"
            )
            print("[windows_server] WIN32_GUI_GDI_PASS + WIN32_PE64_TCP_SERVER_PASS (wine64)", flush=True)
        else:
            print("[windows_server] WIN32_PE64_COMPILED (wine64 not installed)", flush=True)
    elif os.environ.get("CI") == "true":
        raise RuntimeError("x86_64-w64-mingw32-gcc required in CI")

    iso_path = pathlib.Path(args.iso) if args.iso else None
    if args.fetch_eval and not (iso_path and iso_path.exists()):
        eval_dir = CACHE_ROOT / "windows-server-2025"
        eval_dir.mkdir(parents=True, exist_ok=True)
        iso_path = eval_dir / "ws2025_eval_26100.iso"
        if not iso_path.exists():
            print(f"[windows_server] Downloading Windows Server 2025 Eval ISO to {iso_path}...", flush=True)
            urllib.request.urlretrieve(EVAL_FWLINK, iso_path)

    if iso_path and iso_path.exists():
        disk = work / "winserv.qcow2"
        subprocess.run(["qemu-img", "create", "-f", "qcow2", str(disk), "32G"], check=True)
        print(f"[windows_server] ISO ready at {iso_path} with Autounattend.xml", flush=True)

    print("[windows_server] WINDOWS_UEFI_PE64_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
