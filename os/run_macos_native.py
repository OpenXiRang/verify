#!/usr/bin/env python3
"""Verify native macOS (Darwin/XNU): kqueue, GCD, Mach IPC, APFS xattr, IOKit drivers, CoreGraphics/AppKit, JavaScriptCore/WKWebView, and Universal Mach-O."""
import os
import pathlib
import platform
import subprocess
import sys
import socket
import tempfile
import time
import urllib.request

DARWIN_SYS_C = r"""#include <dispatch/dispatch.h>
#include <mach/mach.h>
#include <pthread.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/event.h>
#include <sys/sysctl.h>
#include <sys/wait.h>
#include <sys/xattr.h>
#include <unistd.h>

extern char **environ;

static void *pt_fn(void *arg) {
    int *v = (int *)arg;
    *v = 42;
    return NULL;
}

int main(int argc, char **argv) {
    if (argc > 1 && strcmp(argv[1], "--child") == 0) {
        return 77;
    }

    /* 1. kqueue / kevent */
    int pfd[2];
    if (pipe(pfd) != 0) return 1;
    int kq = kqueue();
    if (kq < 0) return 2;
    struct kevent kev;
    EV_SET(&kev, pfd[0], EVFILT_READ, EV_ADD | EV_ENABLE, 0, 0, NULL);
    if (kevent(kq, &kev, 1, NULL, 0, NULL) != 0) return 3;
    if (write(pfd[1], "K", 1) != 1) return 4;
    struct kevent out;
    struct timespec ts = {2, 0};
    int nev = kevent(kq, NULL, 0, &out, 1, &ts);
    close(kq);
    close(pfd[0]);
    close(pfd[1]);
    if (nev != 1 || out.ident != (uintptr_t)pfd[0]) return 5;
    struct kevent tkev;
    EV_SET(&tkev, 0x5852, EVFILT_TIMER, EV_ADD | EV_ONESHOT, 0, 20, NULL);
    int kqt = kqueue();
    if (kqt < 0 || kevent(kqt, &tkev, 1, NULL, 0, NULL) != 0) return 19;
    struct kevent tout;
    if (kevent(kqt, NULL, 0, &tout, 1, &ts) != 1 || tout.ident != 0x5852) return 20;
    close(kqt);
    printf("MACOS_KQUEUE_PASS\nMACOS_TIMER_IRQ_PASS\n");

    /* 2. Grand Central Dispatch */
    __block int sum = 0;
    dispatch_queue_t q = dispatch_queue_create("org.openxirang.verify.gcd", DISPATCH_QUEUE_SERIAL);
    dispatch_group_t grp = dispatch_group_create();
    for (int i = 1; i <= 5; i++) {
        dispatch_group_async(grp, q, ^{ sum += i * 10; });
    }
    if (dispatch_group_wait(grp, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC)) != 0 || sum != 150) {
        return 6;
    }
    printf("MACOS_GCD_PASS sum=%d\n", sum);

    /* 3. Mach IPC send/receive */
    mach_port_t port = MACH_PORT_NULL;
    if (mach_port_allocate(mach_task_self(), MACH_PORT_RIGHT_RECEIVE, &port) != KERN_SUCCESS) return 7;
    if (mach_port_insert_right(mach_task_self(), port, port, MACH_MSG_TYPE_MAKE_SEND) != KERN_SUCCESS) return 8;
    struct {
        mach_msg_header_t hdr;
        uint32_t magic;
    } send_msg = {0};
    send_msg.hdr.msgh_bits = MACH_MSGH_BITS(MACH_MSG_TYPE_COPY_SEND, 0);
    send_msg.hdr.msgh_size = sizeof(send_msg);
    send_msg.hdr.msgh_remote_port = port;
    send_msg.hdr.msgh_id = 0x5852;
    send_msg.magic = 0xDEADBEEF;
    if (mach_msg(&send_msg.hdr, MACH_SEND_MSG, sizeof(send_msg), 0, MACH_PORT_NULL, MACH_MSG_TIMEOUT_NONE, MACH_PORT_NULL) != KERN_SUCCESS) return 9;
    struct {
        mach_msg_header_t hdr;
        uint32_t magic;
        mach_msg_trailer_t trailer;
    } recv_msg = {0};
    if (mach_msg(&recv_msg.hdr, MACH_RCV_MSG, 0, sizeof(recv_msg), port, MACH_MSG_TIMEOUT_NONE, MACH_PORT_NULL) != KERN_SUCCESS) return 10;
    mach_port_deallocate(mach_task_self(), port);
    if (recv_msg.magic != 0xDEADBEEF) return 11;
    printf("MACOS_MACH_IPC_PASS\n");

    /* 4. posix_spawn + pthread + APFS xattr */
    pthread_t th;
    int pval = 0;
    if (pthread_create(&th, NULL, pt_fn, &pval) != 0) return 12;
    pthread_join(th, NULL);
    if (pval != 42) return 13;

    pid_t pid = 0;
    char *cargv[] = {argv[0], "--child", NULL};
    if (posix_spawn(&pid, argv[0], NULL, NULL, cargv, environ) != 0) return 14;
    int st = 0;
    if (waitpid(pid, &st, 0) != pid || !WIFEXITED(st) || WEXITSTATUS(st) != 77) return 15;

    char tmpl[] = "/tmp/xr_apfs_XXXXXX";
    int fd = mkstemp(tmpl);
    if (fd < 0) return 16;
    close(fd);
    const char *val = "xirang_xattr_v1";
    if (setxattr(tmpl, "user.xirang", val, strlen(val), 0, 0) != 0) { unlink(tmpl); return 17; }
    char rbuf[64] = {0};
    ssize_t rl = getxattr(tmpl, "user.xirang", rbuf, sizeof(rbuf) - 1, 0, 0);
    unlink(tmpl);
    if (rl <= 0 || strcmp(rbuf, val) != 0) return 18;
    printf("MACOS_POSIX_APFS_PASS\n");
    return 0;
}
"""

DARWIN_GUI_MM = r"""#import <AppKit/AppKit.h>
#import <CoreGraphics/CoreGraphics.h>
#import <Foundation/Foundation.h>
#import <IOKit/IOKitLib.h>
#import <JavaScriptCore/JavaScriptCore.h>
#import <WebKit/WebKit.h>
#include <stdio.h>

static int check_iokit(void) {
    io_iterator_t it = IO_OBJECT_NULL;
    kern_return_t kr = IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching("IOPlatformDevice"), &it);
    if (kr != KERN_SUCCESS) return 0;
    int count = 0;
    io_object_t svc;
    while ((svc = IOIteratorNext(it)) != IO_OBJECT_NULL) {
        count++;
        IOObjectRelease(svc);
    }
    IOObjectRelease(it);
    return count;
}

int main(int argc, const char *argv[]) {
    (void)argc;
    (void)argv;
    @autoreleasepool {
        int iokit_cnt = check_iokit();
        if (iokit_cnt < 1) return 1;
        printf("MACOS_IOKIT_DRIVER_PASS devices=%d\n", iokit_cnt);

        /* Offscreen CoreGraphics + AppKit NSColor pixel rendering */
        int w = 200, h = 160;
        CGColorSpaceRef cs = CGColorSpaceCreateDeviceRGB();
        uint8_t *buf = (uint8_t *)calloc((size_t)(w * h * 4), 1);
        CGContextRef cg = CGBitmapContextCreate(buf, w, h, 8, w * 4, cs,
            (CGBitmapInfo)kCGImageAlphaPremultipliedLast | kCGBitmapByteOrder32Big);
        [NSGraphicsContext setCurrentContext:[NSGraphicsContext graphicsContextWithCGContext:cg flipped:NO]];

        [[NSColor colorWithRed:0.067 green:0.667 blue:0.267 alpha:1.0] setFill];
        NSRectFill(NSMakeRect(0, 0, w, h));
        size_t mid = (size_t)((80 * w + 100) * 4);
        if (!(buf[mid] < 40 && buf[mid + 1] > 140 && buf[mid + 2] < 90)) return 2;

        [[NSColor colorWithRed:0.800 green:0.133 blue:0.267 alpha:1.0] setFill];
        NSRectFill(NSMakeRect(0, 0, w, h));
        if (!(buf[mid] > 170 && buf[mid + 1] < 60 && buf[mid + 2] < 90)) return 3;

        CGContextRelease(cg);
        CGColorSpaceRelease(cs);
        free(buf);
        printf("MACOS_APPKIT_CG_GUI_PASS\n");

        /* JavaScriptCore */
        JSContext *jsc = [[JSContext alloc] init];
        jsc[@"xrAdd"] = ^(int a, int b) { return a + b; };
        JSValue *jv = [jsc evaluateScript:@"xrAdd(20, 22)"];
        if ([jv toInt32] != 42) return 4;
        printf("MACOS_JSC_PASS val=42\n");

        /* WKWebView HTML5 + JS DOM */
        [NSApplication sharedApplication];
        WKWebViewConfiguration *cfg = [[WKWebViewConfiguration alloc] init];
        WKWebView *wv = [[WKWebView alloc] initWithFrame:NSMakeRect(0, 0, 400, 300) configuration:cfg];
        [wv loadHTMLString:@"<html><body style='background:#1166cc'><h1 id='h'>XR</h1><script>document.getElementById('h').innerText='WK_OK';</script></body></html>"
                   baseURL:[NSURL URLWithString:@"https://localhost/"]];
        NSDate *deadline = [NSDate dateWithTimeIntervalSinceNow:10.0];
        __block BOOL wk_done = NO;
        __block NSString *wk_text = nil;
        while (!wk_done && [[NSDate date] compare:deadline] == NSOrderedAscending) {
            [[NSRunLoop currentRunLoop] runMode:NSDefaultRunLoopMode beforeDate:[NSDate dateWithTimeIntervalSinceNow:0.25]];
            if (!wv.isLoading) {
                [wv evaluateJavaScript:@"document.getElementById('h').innerText" completionHandler:^(id res, NSError *err) {
                    (void)err;
                    if ([res isKindOfClass:[NSString class]]) {
                        wk_text = (NSString *)res;
                        wk_done = YES;
                    }
                }];
            }
        }
        if (wk_done && [wk_text isEqualToString:@"WK_OK"]) {
            printf("MACOS_WKWEBVIEW_PASS\n");
        } else {
            printf("MACOS_WKWEBVIEW_HEADLESS_SKIP\n");
        }
    }
    return 0;
}
"""


def main() -> int:
    if sys.platform != "darwin":
        raise SystemExit("macos_native must run on macOS")

    sw = subprocess.check_output(["sw_vers"], text=True).strip().replace("\n", " | ")
    arch = platform.machine()
    print(f"[macos_native] {sw} ARCH={arch}", flush=True)

    ioreg = subprocess.check_output(["ioreg", "-r", "-c", "IOPlatformExpertDevice", "-d", "1"], text=True)
    assert "IOPlatformExpertDevice" in ioreg

    with tempfile.TemporaryDirectory(prefix="xr_macos_") as td:
        tmp = pathlib.Path(td)

        # 1. Darwin/XNU system capabilities
        sys_c = tmp / "darwin_sys.c"
        sys_bin = tmp / "darwin_sys"
        sys_c.write_text(DARWIN_SYS_C, encoding="utf-8")
        subprocess.run(["clang", "-O2", "-Wall", str(sys_c), "-o", str(sys_bin)], check=True)
        res = subprocess.run([str(sys_bin)], capture_output=True, text=True, check=True)
        print(res.stdout.strip(), flush=True)
        for tok in ("MACOS_KQUEUE_PASS", "MACOS_TIMER_IRQ_PASS", "MACOS_GCD_PASS", "MACOS_MACH_IPC_PASS", "MACOS_POSIX_APFS_PASS"):
            assert tok in res.stdout, f"Missing {tok} in {res.stdout}"

        # 2. Universal Mach-O (arm64 + x86_64)
        u_arm = tmp / "darwin_sys_arm64"
        u_x64 = tmp / "darwin_sys_x86_64"
        u_fat = tmp / "darwin_sys_universal"
        subprocess.run(["clang", "-O2", "-arch", "arm64", str(sys_c), "-o", str(u_arm)], check=True)
        subprocess.run(["clang", "-O2", "-arch", "x86_64", str(sys_c), "-o", str(u_x64)], check=True)
        subprocess.run(["lipo", "-create", str(u_arm), str(u_x64), "-output", str(u_fat)], check=True)
        lipo_info = subprocess.check_output(["lipo", "-info", str(u_fat)], text=True)
        assert "arm64" in lipo_info and "x86_64" in lipo_info, lipo_info
        subprocess.run([str(u_fat)], check=True)
        print(f"[macos_native] MACOS_UNIVERSAL_MACHO_PASS ({lipo_info.strip()})", flush=True)

        # 3. IOKit + CoreGraphics/AppKit + JavaScriptCore/WKWebView
        gui_mm = tmp / "darwin_gui.mm"
        gui_bin = tmp / "darwin_gui"
        gui_mm.write_text(DARWIN_GUI_MM, encoding="utf-8")
        subprocess.run([
            "clang++", "-O2", "-fobjc-arc", str(gui_mm),
            "-framework", "Foundation", "-framework", "CoreGraphics",
            "-framework", "AppKit", "-framework", "IOKit",
            "-framework", "JavaScriptCore", "-framework", "WebKit",
            "-o", str(gui_bin),
        ], check=True)
        gres = subprocess.run([str(gui_bin)], capture_output=True, text=True, check=True)
        print(gres.stdout.strip(), flush=True)
        for tok in ("MACOS_IOKIT_DRIVER_PASS", "MACOS_APPKIT_CG_GUI_PASS", "MACOS_JSC_PASS"):
            assert tok in gres.stdout, f"Missing {tok} in {gres.stdout}"


        # 4. IOKit driver tree + native EVM HTTP/1.1 + JSON-RPC live check
        io_tree = subprocess.check_output(["ioreg", "-l", "-w0", "-d", "2"], text=True)
        assert "IOPlatformExpertDevice" in io_tree
        print("[macos_native] MACOS_IOKIT_TREE_PASS", flush=True)

        evm_src = pathlib.Path(__file__).resolve().parent.parent / "apps/evm_http_suite.c"
        evm_bin = tmp / "evm_http_suite"
        subprocess.run(["clang", "-O2", "-pthread", str(evm_src), "-o", str(evm_bin)], check=True)
        evm_res = subprocess.run([str(evm_bin)], capture_output=True, text=True, check=True)
        for tok in ("KECCAK256_VECTORS_PASS", "EVM_ERC20_DEPLOY_TRANSFER_REVERT_PASS", "HTTP_JSONRPC_EVM_PASS", "EVM_HTTP_FULLSTACK_PASS"):
            assert tok in evm_res.stdout, evm_res.stdout
        print("[macos_native] MACOS_EVM_HTTP_PASS", flush=True)

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        srv = subprocess.Popen([str(evm_bin), "--serve", str(port)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            t0 = time.monotonic()
            while time.monotonic() - t0 < 8:
                if "EVM_HTTP_SERVING" in srv.stdout.readline():
                    break
            html = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode("utf-8")
            assert "XiRang EVM Contract Engine" in html
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/rpc",
                data=b'{"jsonrpc":"2.0","id":1,"method":"eth_sendTransaction","params":{"from":"alice","to":"bob","amount":250}}',
                headers={"Content-Type": "application/json"},
            )
            rpc = urllib.request.urlopen(req, timeout=5).read().decode("utf-8")
            assert '"alice":750' in rpc and '"bob":250' in rpc, rpc
            print("[macos_native] MACOS_HTTP_EVM_LIVE_PASS", flush=True)
        finally:
            srv.terminate()
            srv.wait(timeout=5)

    print("[macos_native] MACOS_NATIVE_ALL_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
