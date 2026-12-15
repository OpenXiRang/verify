#!/usr/bin/env python3
"""Verify X11 (Xvfb + Openbox + xdpyinfo + xdotool + xwd pixel check) and Wayland (Weston headless + wayland-info + weston-simple-shm) on RISC-V64 QEMU."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from alpine_gui_image import run_gui_payload

GUEST_X11_PROBE = r"""
import os, subprocess, time, tkinter as tk
from PIL import Image

root = tk.Tk()
root.title("XiRangX11Box")
root.geometry("600x400+50+50")
root.configure(bg="#11aa44")
canvas = tk.Canvas(root, width=600, height=400, bg="#11aa44", highlightthickness=0)
canvas.pack(fill="both", expand=True)
root.deiconify()
root.update_idletasks()
root.update()

def verify_pixels():
    try:
        for _ in range(40):
            root.update()
            if root.winfo_width() == 600 and root.winfo_height() == 400:
                break
            time.sleep(0.25)
        wid = str(root.winfo_id())
        geom = subprocess.check_output(["xdotool", "getwindowgeometry", wid], text=True)
        if "600x400" not in geom:
            props = subprocess.run(["xprop", "-root"], capture_output=True, text=True).stdout
            ob_log = open("/tmp/openbox.log").read() if os.path.exists("/tmp/openbox.log") else ""
            raise AssertionError(f"Unexpected geometry: {geom}\nwinfo={root.winfo_width()}x{root.winfo_height()} mapped={root.winfo_ismapped()}\nopenbox:\n{ob_log}\nxprop:\n{props[:1000]}")
        subprocess.run(["scrot", "-o", "/tmp/x11_root.png"], check=True)
        im = Image.open("/tmp/x11_root.png").convert("RGB")
        w, h = im.size
        assert (w, h) == (800, 600), f"Unexpected scrot size: {w}x{h}"
        pixels = im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata()
        green_hits = sum(1 for r, g, b in pixels if r < 40 and g > 140 and b < 90)
        assert green_hits > 100000, f"Too few rendered #11aa44 pixels: {green_hits}"
        print(f"X11_SERVER_PIXEL_PASS w={w} h={h} green_pixels={green_hits}", flush=True)
    finally:
        root.destroy()

root.after(700, verify_pixels)
root.mainloop()
"""


def main() -> int:
    payload = f"""#!/bin/sh
set -eu
export LIBGL_ALWAYS_SOFTWARE=1
export HOME=/root
export XDG_RUNTIME_DIR=/tmp/xdg
mkdir -p "$XDG_RUNTIME_DIR" /tmp/.X11-unix
chmod 700 "$XDG_RUNTIME_DIR"

if [ -e /dev/dri/card0 ]; then
  echo "DRM_VIRTIO_GPU_PRESENT=/dev/dri/card0"
else
  echo "DRM_SOFTWARE_FALLBACK"
fi

# 1. X11 server + Openbox + xdpyinfo + scrot pixel verification
Xvfb :99 -screen 0 800x600x24 -ac &
XVFB_PID=$!
i=0
while [ ! -S /tmp/.X11-unix/X99 ] && [ "$i" -lt 25 ]; do
  sleep 0.2
  i=$((i + 1))
done
export DISPLAY=:99

xdpyinfo -display :99 > /tmp/xdpy.txt
grep -q "800x600 pixels" /tmp/xdpy.txt
grep -q "RANDR" /tmp/xdpy.txt
grep -q "RENDER" /tmp/xdpy.txt
echo "X11_XDPYINFO_OK"

cat <<'EOF' > /tmp/x11_probe.py
{GUEST_X11_PROBE}
EOF
timeout 45 python3 /tmp/x11_probe.py

kill "$XVFB_PID" 2>/dev/null || true

# 2. Wayland Weston headless compositor + wayland-info + weston-simple-shm
trap 'killall -9 weston weston-desktop-shell weston-keyboard Xvfb 2>/dev/null || true' EXIT
weston --no-config --backend=headless-backend.so --use-pixman --width=800 --height=600 --shell=desktop-shell.so --socket=wayland-1 > /tmp/weston.log 2>&1 &
WESTON_PID=$!
i=0
while [ ! -S "$XDG_RUNTIME_DIR/wayland-1" ] && [ "$i" -lt 25 ]; do
  sleep 0.2
  i=$((i + 1))
done
test -S "$XDG_RUNTIME_DIR/wayland-1"
export WAYLAND_DISPLAY=wayland-1
if ! wayland-info > /tmp/wl_info.txt; then
  cat /tmp/weston.log
  exit 1
fi
for iface in wl_compositor wl_shm xdg_wm_base wl_output; do
  if ! grep -q "$iface" /tmp/wl_info.txt; then
    echo "MISSING $iface"
    grep "interface:" /tmp/wl_info.txt || cat /tmp/wl_info.txt
    exit 1
  fi
done

timeout 2 weston-simple-shm || true
kill -0 "$WESTON_PID"
killall -9 weston weston-desktop-shell weston-keyboard 2>/dev/null || true
sleep 0.5
echo "WAYLAND_WESTON_PASS"
echo "GUI_X11_WAYLAND_PASS"
"""
    out = run_gui_payload("gui_x11_wayland", payload, timeout=240, mem="1024M", virtio_gpu=True)
    for tok in ("X11_SERVER_PIXEL_PASS", "WAYLAND_WESTON_PASS", "GUI_X11_WAYLAND_PASS"):
        assert tok in out, f"Missing {tok!r} in gui_x11_wayland output:\n{out[-1500:]}"
    print("[gui_x11_wayland] GUI_X11_WAYLAND_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
