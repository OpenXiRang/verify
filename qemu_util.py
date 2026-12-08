"""Shared QEMU / subprocess runner with strict try...finally cleanup."""
import os
import pty
import selectors
import subprocess
import sys
import time
import urllib.request
import pathlib


def download(url: str, dest: pathlib.Path) -> pathlib.Path:
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    print(f"Downloading {url} -> {dest}", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "OpenXiRang-Verify/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp, open(tmp, "wb") as out:
        while True:
            blk = resp.read(65536)
            if not blk:
                break
            out.write(blk)
    tmp.replace(dest)
    return dest


def run_pty(cmd: list[str], timeout: int = 120, interact=None, echo: bool = True) -> tuple[int, str]:
    master, slave = pty.openpty()
    proc = subprocess.Popen(cmd, stdin=slave, stdout=slave, stderr=slave, close_fds=True)
    os.close(slave)
    os.set_blocking(master, False)
    sel = selectors.DefaultSelector()
    sel.register(master, selectors.EVENT_READ)
    buf = bytearray()
    t0 = time.monotonic()
    state = {"step": 0}
    stopped_early = False
    try:
        while time.monotonic() - t0 < timeout:
            events = sel.select(timeout=0.2)
            if events:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                buf.extend(chunk)
                if echo:
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.flush()
                if interact is not None and interact(master, bytes(buf), state):
                    stopped_early = True
                    break
            if proc.poll() is not None and not events:
                break
        else:
            raise TimeoutError(f"Timed out after {timeout}s: {' '.join(cmd)}")
        if stopped_early:
            rc = 0
        else:
            rc = proc.wait(timeout=5) if proc.poll() is None else proc.returncode
    finally:
        sel.close()
        os.close(master)
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
    return rc, buf.decode("utf-8", errors="replace")
