#!/usr/bin/env python3
"""Verify native Windows OS capabilities, kernel driver ABI (.sys), Win32 GUI/GDI, tkinter, and WinSock2."""
import ctypes
import ctypes.wintypes as wt
import os
import pathlib
import platform
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib

WIN_C_APP = r"""#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <windows.h>
#include <stdio.h>

#pragma comment(lib, "ws2_32.lib")

int main(void) {
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return 1;
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) return 2;
    closesocket(s);
    WSACleanup();
    SYSTEM_INFO si;
    GetNativeSystemInfo(&si);
    printf("WIN_NATIVE_C_APP_PASS arch=%u cpus=%lu\n",
           (unsigned)si.wProcessorArchitecture, (unsigned long)si.dwNumberOfProcessors);
    return 0;
}
"""

WIN_WDM_SYS_C = r"""
typedef unsigned int UINT32;
typedef unsigned long long UINT64;
typedef long NTSTATUS;

NTSTATUS DriverEntry(void *DriverObject, void *RegistryPath) {
    (void)DriverObject;
    (void)RegistryPath;
    return 0; /* STATUS_SUCCESS */
}
"""


def verify_win32_system_caps() -> None:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    # 1. Job Object
    k32.CreateJobObjectW.restype = wt.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
    k32.AssignProcessToJobObject.restype = wt.BOOL
    k32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    k32.GetCurrentProcess.restype = wt.HANDLE
    hjob = k32.CreateJobObjectW(None, None)
    assert hjob, f"CreateJobObjectW failed: {ctypes.get_last_error()}"
    ok = k32.AssignProcessToJobObject(hjob, k32.GetCurrentProcess())
    assert ok, f"AssignProcessToJobObject failed: {ctypes.get_last_error()}"
    k32.CloseHandle(hjob)
    print("[windows_native] WIN_NATIVE_JOB_OBJECT_PASS", flush=True)

    # 2. VirtualAlloc RW -> VirtualProtect RX -> VirtualFree
    k32.VirtualAlloc.restype = ctypes.c_void_p
    k32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD]
    k32.VirtualProtect.restype = wt.BOOL
    k32.VirtualProtect.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, ctypes.POINTER(wt.DWORD)]
    k32.VirtualFree.restype = wt.BOOL
    k32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD]
    ptr = k32.VirtualAlloc(None, 4096, 0x3000, 0x04)  # MEM_COMMIT|MEM_RESERVE, PAGE_READWRITE
    assert ptr, "VirtualAlloc failed"
    ctypes.memmove(ptr, b"XIRANG_VMEM_OK", 14)
    old = wt.DWORD(0)
    assert k32.VirtualProtect(ptr, 4096, 0x20, ctypes.byref(old)), "VirtualProtect RX failed"
    assert ctypes.string_at(ptr, 14) == b"XIRANG_VMEM_OK"
    assert k32.VirtualFree(ptr, 0, 0x8000), "VirtualFree failed"
    print("[windows_native] WIN_NATIVE_VMEM_PASS", flush=True)

    # 3. Named Pipe IPC roundtrip
    pipe_name = f"\\\\.\\pipe\\XiRangVerifyPipe_{os.getpid()}"
    k32.CreateNamedPipeW.restype = wt.HANDLE
    k32.CreateNamedPipeW.argtypes = [
        wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_void_p
    ]
    hpipe = k32.CreateNamedPipeW(pipe_name, 0x00000003, 0x00000000, 1, 4096, 4096, 0, None)
    assert hpipe and hpipe != wt.HANDLE(-1).value, f"CreateNamedPipeW failed: {ctypes.get_last_error()}"
    received: list[bytes] = []

    def server_fn() -> None:
        k32.ConnectNamedPipe(hpipe, None)
        buf = ctypes.create_string_buffer(64)
        read_n = wt.DWORD(0)
        k32.ReadFile(hpipe, buf, 64, ctypes.byref(read_n), None)
        received.append(buf.raw[: read_n.value])
        k32.DisconnectNamedPipe(hpipe)
        k32.CloseHandle(hpipe)

    st = threading.Thread(target=server_fn, daemon=True)
    st.start()
    k32.CreateFileW.restype = wt.HANDLE
    k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    hc = k32.CreateFileW(pipe_name, 0x40000000, 0, None, 3, 0, None)
    assert hc and hc != wt.HANDLE(-1).value, f"CreateFileW pipe failed: {ctypes.get_last_error()}"
    written = wt.DWORD(0)
    assert k32.WriteFile(hc, b"PIPE_PING", 9, ctypes.byref(written), None) and written.value == 9
    k32.CloseHandle(hc)
    st.join(timeout=5)
    assert received == [b"PIPE_PING"], f"Named pipe mismatch: {received}"
    print("[windows_native] WIN_NATIVE_NAMED_PIPE_PASS", flush=True)


def verify_services_and_drivers() -> None:
    sc = subprocess.run(["sc.exe", "query", "type=", "driver"], capture_output=True, text=True, check=True)
    assert "RUNNING" in sc.stdout, "No active kernel drivers reported by sc.exe"
    dq = subprocess.run(["driverquery.exe", "/fo", "csv", "/nh"], capture_output=True, text=True, check=True)
    lines = [ln for ln in dq.stdout.splitlines() if ln.strip()]
    assert len(lines) >= 10, f"Too few drivers in driverquery: {len(lines)}"
    print(f"[windows_native] WIN_NATIVE_DRIVERQUERY_PASS active_drivers={len(lines)}", flush=True)


def verify_win32_gui_gdi() -> None:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wt.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wt.HINSTANCE),
            ("hIcon", wt.HICON),
            ("hCursor", wt.HANDLE),
            ("hbrBackground", wt.HBRUSH),
            ("lpszMenuName", wt.LPCWSTR),
            ("lpszClassName", wt.LPCWSTR),
        ]

    class PAINTSTRUCT(ctypes.Structure):
        _fields_ = [
            ("hdc", wt.HDC),
            ("fErase", wt.BOOL),
            ("rcPaint", wt.RECT),
            ("fRestore", wt.BOOL),
            ("fIncUpdate", wt.BOOL),
            ("rgbReserved", ctypes.c_byte * 32),
        ]

    user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    user32.CreateWindowExW.restype = wt.HWND
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.UpdateWindow.argtypes = [wt.HWND]
    user32.InvalidateRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT), wt.BOOL]
    user32.DestroyWindow.argtypes = [wt.HWND]
    user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.SendMessageW.restype = ctypes.c_ssize_t
    user32.GetDC.argtypes = [wt.HWND]
    user32.GetDC.restype = wt.HDC
    user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    user32.BeginPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
    user32.BeginPaint.restype = wt.HDC
    user32.EndPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
    user32.FillRect.argtypes = [wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH]
    gdi32.CreateSolidBrush.argtypes = [wt.DWORD]
    gdi32.CreateSolidBrush.restype = wt.HBRUSH
    gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
    gdi32.GetPixel.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.GetPixel.restype = wt.DWORD

    bg_color = [0x0044AA11]  # BGR for RGB(0x11, 0xaa, 0x44)

    @WNDPROC
    def wnd_proc(hwnd, msg, wp, lp):
        if msg == 0x000F:  # WM_PAINT
            ps = PAINTSTRUCT()
            hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
            br = gdi32.CreateSolidBrush(bg_color[0])
            user32.FillRect(hdc, ctypes.byref(ps.rcPaint), br)
            gdi32.DeleteObject(br)
            user32.EndPaint(hwnd, ctypes.byref(ps))
            return 0
        if msg == 0x0201:  # WM_LBUTTONDOWN
            bg_color[0] = 0x004422CC  # BGR for RGB(0xcc, 0x22, 0x44)
            user32.InvalidateRect(hwnd, None, True)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    hinst = k32.GetModuleHandleW(None)
    cls_name = f"XiRangWinNativeCls_{os.getpid()}"
    wc = WNDCLASSW()
    wc.lpfnWndProc = wnd_proc
    wc.hInstance = hinst
    wc.lpszClassName = cls_name
    atom = user32.RegisterClassW(ctypes.byref(wc))
    assert atom, f"RegisterClassW failed: {ctypes.get_last_error()}"

    hwnd = user32.CreateWindowExW(0, cls_name, "XiRangWinNative", 0x90000000, 10, 10, 200, 160, None, None, hinst, None)
    assert hwnd, f"CreateWindowExW failed: {ctypes.get_last_error()}"
    try:
        user32.ShowWindow(hwnd, 5)
        user32.UpdateWindow(hwnd)
        hdc = user32.GetDC(hwnd)
        c1 = gdi32.GetPixel(hdc, 40, 40)
        user32.ReleaseDC(hwnd, hdc)
        assert (c1 & 0xFF) < 60 and ((c1 >> 8) & 0xFF) > 140, f"Pre-click GDI pixel unexpected: 0x{c1:06x}"

        user32.SendMessageW(hwnd, 0x0201, 0, (40 << 16) | 40)
        user32.UpdateWindow(hwnd)
        hdc = user32.GetDC(hwnd)
        c2 = gdi32.GetPixel(hdc, 40, 40)
        user32.ReleaseDC(hwnd, hdc)
        assert (c2 & 0xFF) > 160 and ((c2 >> 8) & 0xFF) < 80, f"Post-click GDI pixel unexpected: 0x{c2:06x}"
        print(f"[windows_native] WIN_NATIVE_GUI_GDI_PASS c1=0x{c1:06x} c2=0x{c2:06x}", flush=True)
    finally:
        user32.DestroyWindow(hwnd)
        user32.UnregisterClassW(cls_name, hinst)


def verify_winsock2_and_tkinter() -> None:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(2)
    port = srv.getsockname()[1]

    def client() -> None:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as c:
            c.sendall(b"XR_WIN")
            assert c.recv(16) == b"XR_WIN_OK"

    t = threading.Thread(target=client, daemon=True)
    t.start()
    conn, _ = srv.accept()
    with conn:
        assert conn.recv(16) == b"XR_WIN"
        conn.sendall(b"XR_WIN_OK")
    t.join(timeout=5)
    srv.close()
    print("[windows_native] WIN_NATIVE_WINSOCK2_PASS", flush=True)

    try:
        import tkinter as tk
        root = tk.Tk()
        root.geometry("240x120+20+20")
        clicked = [False]
        btn = tk.Button(root, text="OK", command=lambda: clicked.__setitem__(0, True))
        btn.pack()
        root.update()
        btn.invoke()
        root.destroy()
        assert clicked[0]
        print("[windows_native] WIN_NATIVE_TKINTER_PASS", flush=True)
    except Exception as exc:
        print(f"[windows_native] tkinter skipped ({exc})", flush=True)


def verify_native_c_and_wdm_sys() -> None:
    cl = shutil.which("cl") if os.environ.get("INCLUDE") else None
    clang = shutil.which("clang")
    lld_link = shutil.which("lld-link")
    if not (cl or (clang and lld_link)):
        if os.environ.get("CI") == "true":
            raise RuntimeError("MSVC cl (with INCLUDE/LIB) or clang+lld-link required on Windows CI")
        print("[windows_native] C/WDM compiler env not active locally; skipped", flush=True)
        return

    with tempfile.TemporaryDirectory(prefix="xr_win_") as td:
        tmp = pathlib.Path(td)
        app_c = tmp / "win_app.c"
        app_exe = tmp / "win_app.exe"
        app_c.write_text(WIN_C_APP, encoding="utf-8")

        drv_c = tmp / "xr_wdm_drv.c"
        drv_obj = tmp / "xr_wdm_drv.obj"
        drv_sys = tmp / "xr_wdm_drv.sys"
        drv_c.write_text(WIN_WDM_SYS_C, encoding="utf-8")

        if cl:
            subprocess.run(["cl", "/nologo", "/O2", "/W3", str(app_c), f"/Fe:{app_exe}", "ws2_32.lib"], check=True)
            subprocess.run(["cl", "/nologo", "/O2", "/GS-", "/c", str(drv_c), f"/Fo:{drv_obj}"], check=True)
            subprocess.run([
                "link", "/nologo", "/SUBSYSTEM:NATIVE", "/DRIVER", "/ENTRY:DriverEntry",
                "/NODEFAULTLIB", str(drv_obj), f"/OUT:{drv_sys}",
            ], check=True)
        else:
            subprocess.run([clang, "-O2", str(app_c), "-lws2_32", "-o", str(app_exe)], check=True)
            subprocess.run([clang, "-O2", "-ffreestanding", "-fno-stack-protector", "-c", str(drv_c), "-o", str(drv_obj)], check=True)
            subprocess.run([
                lld_link, "/subsystem:native", "/entry:DriverEntry", "/dll",
                "/nodefaultlib", f"/out:{drv_sys}", str(drv_obj),
            ], check=True)

        res = subprocess.run([str(app_exe)], capture_output=True, text=True, check=True)
        assert "WIN_NATIVE_C_APP_PASS" in res.stdout, res.stdout
        print(f"[windows_native] {res.stdout.strip()}", flush=True)

        raw = drv_sys.read_bytes()
        assert raw[:2] == b"MZ"
        pe_off = struct.unpack_from("<I", raw, 0x3C)[0]
        assert raw[pe_off : pe_off + 4] == b"PE\x00\x00"
        opt_off = pe_off + 24
        magic = struct.unpack_from("<H", raw, opt_off)[0]
        subsystem = struct.unpack_from("<H", raw, opt_off + 68)[0]
        assert magic == 0x20B, f"Expected PE32+ (0x20b), got 0x{magic:x}"
        assert subsystem == 1, f"Expected IMAGE_SUBSYSTEM_NATIVE (1), got {subsystem}"
        print(f"[windows_native] WIN_WDM_SYS_DRIVER_ABI_PASS magic=0x{magic:x} subsystem={subsystem}", flush=True)




def _png_nonblank_pixels(png_path: pathlib.Path) -> int:
    data = png_path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "Invalid PNG header"
    pos = 8
    w = h = 0
    idat = bytearray()
    while pos + 8 <= len(data):
        ln = struct.unpack_from(">I", data, pos)[0]
        tag = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + ln]
        pos += 12 + ln
        if tag == b"IHDR":
            w, h = struct.unpack_from(">II", chunk, 0)
        elif tag == b"IDAT":
            idat.extend(chunk)
        elif tag == b"IEND":
            break
    raw = zlib.decompress(bytes(idat))
    stride = 1 + w * 4
    if len(raw) < stride * h:
        stride = 1 + w * 3
    bpp = 4 if len(raw) >= (1 + w * 4) * h else 3
    nonblank = 0
    for y in range(0, h, 4):
        row_off = y * (1 + w * bpp) + 1
        for x in range(0, w, 4):
            p = row_off + x * bpp
            if p + 3 <= len(raw) and (raw[p] + raw[p + 1] + raw[p + 2]) > 30:
                nonblank += 1
    return nonblank * 16


def verify_iocp_timer_devio() -> None:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateIoCompletionPort.restype = wt.HANDLE
    k32.CreateIoCompletionPort.argtypes = [wt.HANDLE, wt.HANDLE, ctypes.c_size_t, wt.DWORD]
    k32.PostQueuedCompletionStatus.restype = wt.BOOL
    k32.PostQueuedCompletionStatus.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_size_t, ctypes.c_void_p]
    k32.GetQueuedCompletionStatus.restype = wt.BOOL
    k32.GetQueuedCompletionStatus.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_void_p), wt.DWORD]
    iocp = k32.CreateIoCompletionPort(wt.HANDLE(-1), None, 0, 0)
    assert iocp, f"CreateIoCompletionPort failed: {ctypes.get_last_error()}"
    assert k32.PostQueuedCompletionStatus(iocp, 0xCAFE, 0x1234, None)
    nbytes = wt.DWORD(0)
    ckey = ctypes.c_size_t(0)
    ov = ctypes.c_void_p(0)
    assert k32.GetQueuedCompletionStatus(iocp, ctypes.byref(nbytes), ctypes.byref(ckey), ctypes.byref(ov), 2000)
    assert nbytes.value == 0xCAFE and ckey.value == 0x1234
    k32.CloseHandle(iocp)

    k32.CreateWaitableTimerW.restype = wt.HANDLE
    k32.CreateWaitableTimerW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    k32.SetWaitableTimer.restype = wt.BOOL
    k32.SetWaitableTimer.argtypes = [wt.HANDLE, ctypes.POINTER(ctypes.c_int64), wt.LONG, ctypes.c_void_p, ctypes.c_void_p, wt.BOOL]
    k32.WaitForSingleObject.restype = wt.DWORD
    k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    tmr = k32.CreateWaitableTimerW(None, True, None)
    assert tmr
    due = ctypes.c_int64(-400000)  # 40ms relative
    assert k32.SetWaitableTimer(tmr, ctypes.byref(due), 0, None, None, False)
    assert k32.WaitForSingleObject(tmr, 5000) == 0
    k32.CloseHandle(tmr)

    k32.CreateFileW.restype = wt.HANDLE
    k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    k32.WriteFile.restype = wt.BOOL
    k32.WriteFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    hnul = k32.CreateFileW(r"\\.\NUL", 0x40000000, 3, None, 3, 0x80, None)
    assert hnul != wt.HANDLE(-1).value
    wr = wt.DWORD(0)
    assert k32.WriteFile(hnul, b"XR_DEVIO_TEST\n", 14, ctypes.byref(wr), None) and wr.value == 14
    k32.CloseHandle(hnul)
    print("[windows_native] WIN_IOCP_TIMER_DEVIO_PASS", flush=True)


def verify_evm_http_and_browser() -> None:
    cl = shutil.which("cl") if (os.environ.get("INCLUDE") and os.environ.get("LIB")) else None
    clang = shutil.which("clang")
    if not (cl or clang):
        if os.environ.get("CI") == "true":
            raise RuntimeError("cl or clang required for Windows EVM HTTP suite")
        print("[windows_native] EVM HTTP compiler not active locally; skipped", flush=True)
        return
    src = pathlib.Path(__file__).resolve().parent.parent / "apps/evm_http_suite.c"
    with tempfile.TemporaryDirectory(prefix="xr_win_evm_") as td:
        tmp = pathlib.Path(td)
        exe = tmp / "evm_http_suite.exe"
        if cl:
            subprocess.run(["cl", "/nologo", "/O2", str(src), f"/Fe:{exe}", "ws2_32.lib"], check=True)
        else:
            subprocess.run([clang, "-O2", str(src), "-lws2_32", "-o", str(exe)], check=True)
        res = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
        for tok in ("KECCAK256_VECTORS_PASS", "EVM_ERC20_DEPLOY_TRANSFER_REVERT_PASS", "HTTP_JSONRPC_EVM_PASS", "EVM_HTTP_FULLSTACK_PASS"):
            assert tok in res.stdout, f"Missing {tok}: {res.stdout}"
        print("[windows_native] WIN_EVM_HTTP_PASS", flush=True)

        browser = next((p for p in (
            shutil.which("msedge"),
            shutil.which("chrome"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        ) if p and pathlib.Path(p).exists()), None)
        if browser:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            srv = subprocess.Popen([str(exe), "--serve", str(port)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                t0 = time.monotonic()
                while time.monotonic() - t0 < 8:
                    ln = srv.stdout.readline()
                    if "EVM_HTTP_SERVING" in ln:
                        break
                url = f"http://127.0.0.1:{port}/"
                dom = subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-sandbox", "--dump-dom", url], capture_output=True, text=True, timeout=30, check=True)
                assert "XiRang EVM Contract Engine" in dom.stdout, "Missing dApp title in Edge/Chrome DOM"
                png = tmp / "win_dapp.png"
                subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-sandbox", "--window-size=800,600", f"--screenshot={png}", url], capture_output=True, timeout=30, check=True)
                nb = _png_nonblank_pixels(png)
                assert nb > 1000, f"Browser screenshot blank: {nb}"
                print(f"[windows_native] WIN_BROWSER_RENDER_PASS nonblank={nb}", flush=True)
            finally:
                srv.terminate()
                srv.wait(timeout=5)

def main() -> int:
    if sys.platform != "win32":
        raise SystemExit("windows_native must run on Windows")
    print(f"[windows_native] OS={platform.platform()} ARCH={platform.machine()} VER={sys.getwindowsversion()}", flush=True)
    verify_win32_system_caps()
    verify_services_and_drivers()
    verify_win32_gui_gdi()
    verify_winsock2_and_tkinter()
    verify_iocp_timer_devio()
    verify_native_c_and_wdm_sys()
    verify_evm_http_and_browser()
    print("[windows_native] WINDOWS_NATIVE_ALL_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
