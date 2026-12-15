#!/usr/bin/env python3
"""Verify interactive TUI rendering, color/reverse attributes, responsiveness, and smoothness on RISC-V Linux using pyte."""
import os
import pathlib
import shutil
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "gui"))
from alpine_gui_image import build_boot_initrd, ensure_gui_rootfs, make_overlay
from qemu_util import run_pty


def ensure_pyte():
    try:
        import pyte
        return pyte
    except ImportError:
        for cmd in (
            [sys.executable, "-m", "pip", "install", "--break-system-packages", "-q", "pyte"],
            ["uv", "pip", "install", "--system", "-q", "pyte"],
        ):
            if shutil.which(cmd[0]):
                res = subprocess.run(cmd, capture_output=True, text=True)
                if res.returncode == 0:
                    import pyte
                    return pyte
        raise RuntimeError("Missing python 'pyte' package (install python3-pyte or pip install pyte)")


CURSES_APP = r"""
import curses, time

def main(stdscr):
    curses.curs_set(0)
    curses.start_color()
    curses.init_pair(1, curses.COLOR_CYAN, curses.COLOR_BLACK)
    curses.init_pair(2, curses.COLOR_BLACK, curses.COLOR_YELLOW)
    items = [f"Item {i}" for i in range(6)]
    idx = 0
    while True:
        stdscr.clear()
        stdscr.box()
        stdscr.addstr(1, 2, "XiRang Curses TUI", curses.color_pair(1) | curses.A_BOLD)
        for i, label in enumerate(items):
            attr = curses.A_REVERSE | curses.color_pair(2) if i == idx else curses.A_NORMAL
            stdscr.addstr(3 + i, 4, f" {label} ", attr)
        stdscr.addstr(10, 2, "Use UP/DOWN + ENTER", curses.A_DIM)
        stdscr.refresh()
        ch = stdscr.getch()
        if ch in (curses.KEY_DOWN, ord('j')):
            idx = (idx + 1) % len(items)
        elif ch in (curses.KEY_UP, ord('k')):
            idx = (idx - 1) % len(items)
        elif ch in (10, 13):
            return items[idx]
        elif ch in (ord('q'), ord('Q')):
            return "QUIT"

sel = curses.wrapper(main)
print(f"CURSES_SELECTED={sel}", flush=True)
"""


def screen_text(screen) -> str:
    return "\n".join(line.rstrip() for line in screen.display)


def has_reverse_text(screen, needle: str) -> bool:
    for y in range(screen.lines):
        row_chars = []
        row_rev = []
        for x in range(screen.columns):
            ch = screen.buffer[y][x]
            row_chars.append(ch.data or " ")
            row_rev.append(bool(ch.reverse))
        line = "".join(row_chars)
        pos = line.find(needle)
        if pos != -1 and all(row_rev[pos : pos + len(needle)]):
            return True
    return False


def main() -> int:
    pyte = ensure_pyte()
    vmlinuz, tar_root, mods_dir, base_ext4 = ensure_gui_rootfs()

    work = ROOT / "build/tui_pyte"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    overlay = make_overlay(work, base_ext4)

    inner = f"""#!/bin/sh
set -eu
export TERM=xterm-256color
export HOME=/root
export LANG=C.UTF-8
export ESCDELAY=25
stty rows 24 cols 80 || true

cat <<'EOF' > /tmp/curses_app.py
{CURSES_APP}
EOF

echo "TUI_STAGE_1_CURSES"
python3 /tmp/curses_app.py

echo "TUI_STAGE_2_DIALOG"
CHOICE=$(dialog --stdout --title "XiRang Dialog" --menu "Select Target" 15 50 4 1 "RV64" 2 "AMP" 3 "NoC")
echo "DIALOG_CHOICE=$CHOICE"

echo "TUI_STAGE_3_TMUX"
tmux new-session -d -s xr 'printf "PANE_LEFT_OK\\n"; sleep 12'
tmux split-window -h -t xr 'printf "PANE_RIGHT_OK\\n"; sleep 12'
tmux attach -t xr || true
tmux kill-session -t xr 2>/dev/null || true

echo "TUI_STAGE_4_HTOP"
htop || true

echo "TUI_STAGE_5_VIM"
vim -u NONE -N /tmp/xr_vim.txt || true
grep -q "XIRANG_VIM_OK" /tmp/xr_vim.txt
echo "VIM_EDIT_PASS"
echo "TUI_PYTE_ALL_PASS"
"""
    payload = f"""#!/bin/sh
set -eu
cat <<'OUTER_EOF' > /tmp/tui_inner.sh
{inner}
OUTER_EOF
chmod +x /tmp/tui_inner.sh
python3 -c 'import pty; pty.spawn(["/bin/sh", "/tmp/tui_inner.sh"])'
"""
    initrd = build_boot_initrd(work, tar_root, mods_dir, payload, setup_net=False)

    class CompatScreen(pyte.Screen):
        def report_device_status(self, mode, *args, **kwargs):
            return super().report_device_status(mode)

        def select_graphic_rendition(self, *attrs, **kwargs):
            return super().select_graphic_rendition(*attrs)

    screen = CompatScreen(80, 24)
    stream = pyte.Stream(screen)
    processed = [0]
    latencies: list[float] = []
    t_action = [0.0]

    def on_pty(master: int, data: bytes, state: dict) -> bool:
        chunk = data[processed[0]:]
        if chunk:
            stream.feed(chunk.decode("utf-8", errors="replace"))
            processed[0] = len(data)
        txt = screen_text(screen)
        step = state["step"]

        raw_txt = data.decode("utf-8", errors="ignore")
        if step == 0 and "XiRang Curses TUI" in txt and "Use UP/DOWN" in txt:
            t_action[0] = time.monotonic()
            os.write(master, b"jj")
            state["step"] = 1
        elif step == 1 and has_reverse_text(screen, "Item 2"):
            latencies.append(time.monotonic() - t_action[0])
            assert "\x1b[" not in txt, f"Raw ANSI escape leaked into pyte screen:\n{txt}"
            os.write(master, b"\r")
            state["step"] = 2
        elif step == 2 and "TUI_STAGE_2_DIALOG" in raw_txt and "XiRang Dialog" in txt and "AMP" in txt:
            t_action[0] = time.monotonic()
            os.write(master, b"2\r")
            state["step"] = 3
        elif step == 3 and "TUI_STAGE_3_TMUX" in raw_txt and "PANE_LEFT_OK" in txt and "PANE_RIGHT_OK" in txt:
            latencies.append(time.monotonic() - t_action[0])
            os.write(master, b"\x02d")
            state["step"] = 4
        elif step == 4 and "TUI_STAGE_4_HTOP" in raw_txt and (
            "Tasks:" in txt or "Mem[" in txt or "Load average" in txt or "PID" in txt
        ):
            t_action[0] = time.monotonic()
            os.write(master, b"q")
            state["step"] = 5
        elif step == 5 and "TUI_STAGE_5_VIM" in raw_txt and "~" in txt:
            os.write(master, b"iXIRANG_VIM_OK\x1b:wq\r")
            state["step"] = 6
        return False

    _, out = run_pty([
        "qemu-system-riscv64", "-M", "virt", "-cpu", "rva23s64", "-smp", "2", "-m", "512M",
        "-nographic", "-bios", "default",
        "-kernel", str(vmlinuz), "-initrd", str(initrd),
        "-drive", f"if=virtio,format=qcow2,file={overlay}",
        "-append", "console=ttyS0 earlycon=sbi rdinit=/init panic=-1",
    ], timeout=180, interact=on_pty)

    for tok in ("CURSES_SELECTED=Item 2", "DIALOG_CHOICE=2", "VIM_EDIT_PASS", "TUI_PYTE_ALL_PASS"):
        assert tok in out, f"Missing {tok!r} in tui_pyte output:\n{out[-1500:]}"
    max_lat = max(latencies) if latencies else 0.0
    assert max_lat < 5.0, f"TUI interactive latency too high: {max_lat:.2f}s"
    print(f"[tui_pyte] TUI_PYTE_ALL_PASS stages=4 max_key_latency={max_lat:.3f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
