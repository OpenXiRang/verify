#!/usr/bin/env python3
"""Verify Tcl/Tk (wish + Python tkinter) under X11 and Qt6 (PyQt6) under both X11 (xcb) and Wayland (weston)."""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from alpine_gui_image import run_gui_payload

WISH_TCL = r"""
wm title . "XiRangWish"
wm geometry . 400x300+40+40
canvas .c -width 400 -height 240 -bg "#00aa55" -highlightthickness 0
pack .c -fill both -expand 1
button .b -text "ClickMe" -height 2 -command {
    .c configure -bg "#ff5500"
    set f [open "/tmp/wish_clicked" w]
    puts $f "WISH_CLICKED"
    close $f
}
pack .b -fill x
"""

TKINTER_PY = r"""
import tkinter as tk
root = tk.Tk()
root.title("XiRangTkinter")
root.geometry("400x300+60+60")
e = tk.Entry(root)
e.place(x=10, y=10, width=380, height=30)
def on_click():
    c.configure(bg="#ee3366")
    with open("/tmp/tk_result.txt", "w") as f:
        f.write(e.get())
b = tk.Button(root, text="Submit", command=on_click)
b.place(x=10, y=50, width=380, height=40)
c = tk.Canvas(root, width=400, height=200, bg="#2255cc", highlightthickness=0)
c.place(x=0, y=100, width=400, height=200)
root.mainloop()
"""

QT_X11_PY = r"""
import sys
from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget, QVBoxLayout, QLineEdit, QPushButton
from PyQt6.QtCore import Qt

app = QApplication(sys.argv)
win = QMainWindow()
win.setWindowTitle("XiRangQt6X11")
win.setGeometry(80, 80, 480, 320)
central = QWidget()
central.setStyleSheet("background-color: #1166cc;")
lay = QVBoxLayout(central)
lay.setContentsMargins(10, 10, 10, 10)
lay.setSpacing(10)
edit = QLineEdit()
edit.setObjectName("xr_edit")
edit.setFixedHeight(30)
btn = QPushButton("Flip")
btn.setFixedHeight(36)
def on_flip():
    central.setStyleSheet("background-color: #cc2244;")
    with open("/tmp/qt_x11_result.txt", "w") as f:
        f.write(edit.text())
btn.clicked.connect(on_flip)
lay.addWidget(edit)
lay.addWidget(btn)
lay.addStretch(1)
win.setCentralWidget(central)
win.show()
sys.exit(app.exec())
"""

QT_WAYLAND_PY = r"""
import sys
from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget, QVBoxLayout, QLineEdit, QPushButton
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtCore import QTimer

app = QApplication(sys.argv)
win = QMainWindow()
win.setWindowTitle("XiRangQt6Wayland")
win.setGeometry(0, 0, 480, 320)
central = QWidget()
central.setAutoFillBackground(True)
def set_bg(hex_color):
    pal = central.palette()
    pal.setColor(QPalette.ColorRole.Window, QColor(hex_color))
    central.setPalette(pal)
    central.update()
    central.repaint()
set_bg("#1166cc")
lay = QVBoxLayout(central)
edit = QLineEdit()
btn = QPushButton("Flip")
def on_flip():
    set_bg("#cc2244")
    app.processEvents()
btn.clicked.connect(on_flip)
lay.addWidget(edit)
lay.addWidget(btn)
lay.addStretch(1)
win.setCentralWidget(central)
win.show()

def step1():
    app.processEvents()
    px1 = central.grab().toImage()
    c1 = px1.pixelColor(240, 200)
    assert c1.blue() > 150 and c1.red() < 60, f"Pre-click Qt Wayland color unexpected: {c1.name()}"
    edit.setText("xr_qt_wayland")
    btn.click()
    QTimer.singleShot(1000, step2)

def step2():
    px2 = central.grab().toImage()
    c2 = px2.pixelColor(240, 200)
    assert c2.red() > 150 and c2.blue() < 100, f"Post-click Qt Wayland color unexpected: {c2.name()}"
    assert edit.text() == "xr_qt_wayland"
    print(f"QT6_WAYLAND_GUI_PASS pre_ok post={c2.name()}", flush=True)
    app.quit()

QTimer.singleShot(600, step1)
sys.exit(app.exec())
"""

PNG_CHECK_PY = r"""
import sys
from PIL import Image
im = Image.open(sys.argv[1]).convert("RGB")
mode = sys.argv[2]
hits = 0
pixels = im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata()
for r, g, b in pixels:
    if mode == "green" and r < 50 and g > 130 and b < 110:
        hits += 1
    elif mode == "orange" and r > 180 and 40 < g < 140 and b < 50:
        hits += 1
    elif mode == "blue" and r < 70 and g < 130 and b > 150:
        hits += 1
    elif mode == "pink" and r > 180 and g < 90 and 50 < b < 150:
        hits += 1
    elif mode == "red" and r > 150 and g < 70 and b < 100:
        hits += 1
assert hits > 10000, f"Color check {mode} failed on {sys.argv[1]}: hits={hits}"
print(f"PIXEL_OK {mode}={hits}", flush=True)
"""


def main() -> int:
    payload = f"""#!/bin/sh
set -eu
export LIBGL_ALWAYS_SOFTWARE=1
export HOME=/root
export XDG_RUNTIME_DIR=/tmp/xdg
mkdir -p "$XDG_RUNTIME_DIR" /tmp/.X11-unix
chmod 700 "$XDG_RUNTIME_DIR"

cat <<'EOF' > /tmp/png_check.py
{PNG_CHECK_PY}
EOF
cat <<'EOF' > /tmp/wish_app.tcl
{WISH_TCL}
EOF
cat <<'EOF' > /tmp/tk_app.py
{TKINTER_PY}
EOF
cat <<'EOF' > /tmp/qt_x11.py
{QT_X11_PY}
EOF
cat <<'EOF' > /tmp/qt_wl.py
{QT_WAYLAND_PY}
EOF

trap 'killall -9 weston weston-desktop-shell weston-keyboard Xvfb 2>/dev/null || true' EXIT

find_wid() {{
  _name="$1"
  _i=0
  while [ "$_i" -lt 40 ]; do
    for _cand in $(xdotool search --name "$_name" 2>/dev/null || true); do
      if ! xdotool getwindowgeometry "$_cand" 2>/dev/null | grep -q "Geometry: 1x1"; then
        echo "$_cand"
        return 0
      fi
    done
    sleep 0.25
    _i=$((_i + 1))
  done
  echo "find_wid timeout for $_name" >&2
  return 1
}}

Xvfb :99 -screen 0 800x600x24 -ac &
XVFB_PID=$!
i=0
while [ ! -S /tmp/.X11-unix/X99 ] && [ "$i" -lt 25 ]; do
  sleep 0.2
  i=$((i + 1))
done
export DISPLAY=:99

# 1. Tcl/Tk wish GUI + xdotool click + scrot pixel diff
wish /tmp/wish_app.tcl &
WISH_PID=$!
WID=$(find_wid "XiRangWish")
sleep 0.5
scrot -o /tmp/wish_pre.png
python3 /tmp/png_check.py /tmp/wish_pre.png green
xdotool mousemove --window "$WID" 200 270 click 1
sleep 0.5
grep -q "WISH_CLICKED" /tmp/wish_clicked
scrot -o /tmp/wish_post.png
python3 /tmp/png_check.py /tmp/wish_post.png orange
kill "$WISH_PID" 2>/dev/null || true
echo "TCLTK_WISH_GUI_PASS"

# 2. Python tkinter GUI + xdotool type & click + scrot pixel diff
python3 /tmp/tk_app.py &
TK_PID=$!
WID=$(find_wid "XiRangTkinter")
sleep 0.5
scrot -o /tmp/tk_pre.png
python3 /tmp/png_check.py /tmp/tk_pre.png blue
xdotool mousemove --window "$WID" 200 25 click 1
sleep 0.2
xdotool type --delay 20 "xr_tk_ok"
sleep 0.2
xdotool mousemove --window "$WID" 200 70 click 1
sleep 0.6
grep -q "xr_tk_ok" /tmp/tk_result.txt
scrot -o /tmp/tk_post.png
python3 /tmp/png_check.py /tmp/tk_post.png pink
kill "$TK_PID" 2>/dev/null || true
echo "PY_TKINTER_GUI_PASS"

# 3. Qt6 under X11 (xcb) + xdotool type & click + scrot pixel diff
QT_QPA_PLATFORM=xcb python3 /tmp/qt_x11.py &
QT_PID=$!
WID=$(find_wid "XiRangQt6X11")
sleep 0.8
scrot -o /tmp/qt_pre.png
python3 /tmp/png_check.py /tmp/qt_pre.png blue
xdotool mousemove --window "$WID" 240 25 click 1
sleep 0.2
xdotool type --delay 20 "xr_qt_x11"
sleep 0.2
xdotool mousemove --window "$WID" 240 68 click 1
sleep 0.6
grep -q "xr_qt_x11" /tmp/qt_x11_result.txt
scrot -o /tmp/qt_post.png
python3 /tmp/png_check.py /tmp/qt_post.png red
kill "$QT_PID" 2>/dev/null || true
echo "QT6_X11_GUI_PASS"

kill "$XVFB_PID" 2>/dev/null || true

# 4. Qt6 under Wayland (weston)
weston --no-config --backend=headless-backend.so --use-pixman --width=800 --height=600 --shell=desktop-shell.so --socket=wayland-1 > /tmp/weston_qt.log 2>&1 &
WESTON_PID=$!
i=0
while [ ! -S "$XDG_RUNTIME_DIR/wayland-1" ] && [ "$i" -lt 25 ]; do
  sleep 0.2
  i=$((i + 1))
done
WAYLAND_DISPLAY=wayland-1 QT_QPA_PLATFORM=wayland python3 /tmp/qt_wl.py
killall -9 weston weston-desktop-shell weston-keyboard 2>/dev/null || true
sleep 0.5

echo "GUI_TOOLKITS_TCLTK_QT6_PASS"
"""
    out = run_gui_payload("gui_toolkits", payload, timeout=240, mem="1024M", virtio_gpu=True)
    for tok in (
        "TCLTK_WISH_GUI_PASS",
        "PY_TKINTER_GUI_PASS",
        "QT6_X11_GUI_PASS",
        "QT6_WAYLAND_GUI_PASS",
        "GUI_TOOLKITS_TCLTK_QT6_PASS",
    ):
        assert tok in out, f"Missing {tok!r} in gui_toolkits output:\n{out[-1500:]}"
    print("[gui_toolkits] GUI_TOOLKITS_TCLTK_QT6_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
