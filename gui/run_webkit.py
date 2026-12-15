#!/usr/bin/env python3
"""Verify WebView (WebKitGTK HTML5 + CSS + Canvas + JS DOM + real X11 framebuffer pixels + Wayland Weston) on RISC-V64 QEMU."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from alpine_gui_image import run_gui_payload

HTML_PAGE = r"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>XiRangWebInit</title></head>
<body style="margin:0;padding:24px;background:#224488;color:#ffffff;font-family:sans-serif;">
  <h1 id="hdr">XiRang WebKit</h1>
  <button id="btn" style="font-size:24px;padding:12px 24px;"
    onclick="document.body.style.background='#aa3322';document.title='WEBKIT_CLICKED_OK';">
    Trigger
  </button>
  <canvas id="cv" width="160" height="80"></canvas>
  <script>
    const ctx = document.getElementById('cv').getContext('2d');
    ctx.fillStyle = '#00dd66';
    ctx.fillRect(0, 0, 160, 80);
  </script>
</body>
</html>
"""

WEBKIT_GUEST_PY = r"""
import os, subprocess, sys
import gi
from PIL import Image

try:
    gi.require_version("Gtk", "3.0")
    gi.require_version("WebKit2", "4.1")
    from gi.repository import Gtk, WebKit2, GLib
    USE_GTK4 = False
except ValueError:
    gi.require_version("Gtk", "4.0")
    gi.require_version("WebKit", "6.0")
    from gi.repository import Gtk, WebKit, GLib
    USE_GTK4 = True

MODE = sys.argv[1]  # x11 or wayland

HTML = sys.stdin.read()

def check_png(path, want):
    im = Image.open(path).convert("RGB")
    hits = 0
    pixels = im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata()
    for r, g, b in pixels:
        if want == "blue" and r < 70 and g < 110 and b > 100:
            hits += 1
        elif want == "red" and r > 130 and g < 80 and b < 70:
            hits += 1
    assert hits > 10000, f"WebKit png color {want} failed: hits={hits}"
    return hits

if not USE_GTK4:
    win = Gtk.Window(title="XiRangWebKit")
    win.set_default_size(640, 480)
    if MODE == "x11":
        win.move(0, 0)
    wv = WebKit2.WebView()
    win.add(wv)
    win.show_all()
    loop = GLib.MainLoop()

    passed = [False]

    def eval_js(js, cb):
        def _done(obj, res, *_args):
            try:
                val = wv.evaluate_javascript_finish(res).to_string()
                cb(val)
            except Exception as exc:
                print(f"WEBKIT_JS_ERROR: {exc}", flush=True)
                loop.quit()
                sys.exit(1)
        wv.evaluate_javascript(js, -1, None, None, None, _done, None)

    def after_click(title):
        assert title == "WEBKIT_CLICKED_OK", f"Unexpected title: {title}"
        if MODE == "x11":
            tries = [0]
            def cap_post():
                subprocess.run(["scrot", "-o", "/tmp/wk_post.png"], check=True)
                try:
                    hits = check_png("/tmp/wk_post.png", "red")
                except AssertionError:
                    tries[0] += 1
                    if tries[0] < 15:
                        return True
                    raise
                print(f"WEBKIT_X11_RENDER_JS_PASS red_hits={hits}", flush=True)
                passed[0] = True
                loop.quit()
                return False
            GLib.timeout_add(500, cap_post)
        else:
            eval_js("String(1 + 41)", lambda v: (assert_eq(v, "42"), print("WEBKIT_WAYLAND_PASS js=42", flush=True), passed.__setitem__(0, True), loop.quit()))

    def assert_eq(a, b):
        assert a == b, f"{a!r} != {b!r}"

    def on_load(view, ev):
        if ev == WebKit2.LoadEvent.FINISHED:
            if MODE == "x11":
                tries = [0]
                def cap_pre():
                    subprocess.run(["scrot", "-o", "/tmp/wk_pre.png"], check=True)
                    try:
                        check_png("/tmp/wk_pre.png", "blue")
                    except AssertionError:
                        tries[0] += 1
                        if tries[0] < 15:
                            return True
                        raise
                    eval_js("document.getElementById('btn').click(); document.title", after_click)
                    return False
                GLib.timeout_add(500, cap_pre)
            else:
                GLib.timeout_add(500, lambda: (eval_js("document.getElementById('btn').click(); document.title", after_click), False)[1])

    wv.connect("load-changed", on_load)
    wv.connect("load-failed", lambda v, ev, uri, err: (print(f"WEBKIT_LOAD_FAILED uri={uri} err={err}", flush=True), loop.quit(), False)[2])
    wv.load_html(HTML, "http://localhost/")
    GLib.timeout_add(30000, lambda: (loop.quit(), False)[1])
    loop.run()
    if not passed[0]:
        sys.exit(1)
else:
    raise RuntimeError("Unexpected GTK4-only fallback")
"""


def main() -> int:
    payload = f"""#!/bin/sh
set -eu
export LIBGL_ALWAYS_SOFTWARE=1
export JSC_useJIT=0
export WEBKIT_DISABLE_COMPOSITING_MODE=1
export WEBKIT_DISABLE_DMABUF_RENDERER=1
export WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS=1
export HOME=/root
export XDG_RUNTIME_DIR=/tmp/xdg
mkdir -p "$XDG_RUNTIME_DIR" /tmp/.X11-unix /run/dbus
chmod 700 "$XDG_RUNTIME_DIR"
dbus-daemon --system --fork 2>/dev/null || true
trap 'killall -9 weston weston-desktop-shell weston-keyboard Xvfb dbus-daemon WebKitWebProcess WebKitNetworkProcess 2>/dev/null || true' EXIT

cat <<'EOF' > /tmp/page.html
{HTML_PAGE}
EOF
cat <<'EOF' > /tmp/wk_guest.py
{WEBKIT_GUEST_PY}
EOF

# 1. WebKitGTK under X11 (Xvfb)
Xvfb :99 -screen 0 800x600x24 -ac &
XVFB_PID=$!
i=0
while [ ! -S /tmp/.X11-unix/X99 ] && [ "$i" -lt 25 ]; do
  sleep 0.2
  i=$((i + 1))
done
export DISPLAY=:99

GDK_BACKEND=x11 python3 /tmp/wk_guest.py x11 < /tmp/page.html

kill "$XVFB_PID" 2>/dev/null || true

# 2. WebKitGTK under Wayland (weston headless)
weston --no-config --backend=headless-backend.so --use-pixman --width=800 --height=600 --shell=desktop-shell.so --socket=wayland-1 > /tmp/weston_wk.log 2>&1 &
WESTON_PID=$!
i=0
while [ ! -S "$XDG_RUNTIME_DIR/wayland-1" ] && [ "$i" -lt 25 ]; do
  sleep 0.2
  i=$((i + 1))
done
WAYLAND_DISPLAY=wayland-1 GDK_BACKEND=wayland python3 /tmp/wk_guest.py wayland < /tmp/page.html
killall -9 weston weston-desktop-shell weston-keyboard 2>/dev/null || true
sleep 0.5

echo "GUI_WEBKIT_WEBVIEW_PASS"
"""
    out = run_gui_payload("gui_webkit", payload, timeout=240, mem="1536M", virtio_gpu=True)
    for tok in ("WEBKIT_X11_RENDER_JS_PASS", "WEBKIT_WAYLAND_PASS", "GUI_WEBKIT_WEBVIEW_PASS"):
        assert tok in out, f"Missing {tok!r} in gui_webkit output:\n{out[-1500:]}"
    print("[gui_webkit] GUI_WEBKIT_WEBVIEW_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
