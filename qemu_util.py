"""Shared QEMU / subprocess runner with liveness heartbeat and deadlock detection."""
import os
import pathlib
import pty
import selectors
import signal
import subprocess
import sys
import time
import urllib.request


def download(url: str, dest: pathlib.Path, timeout: int = 120) -> pathlib.Path:
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    print(f"Downloading {url} -> {dest}", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "OpenXiRang-Verify/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp, "wb") as out:
        while True:
            blk = resp.read(65536)
            if not blk:
                break
            out.write(blk)
    tmp.replace(dest)
    return dest


def _terminate_pg(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except OSError:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            proc.kill()
        proc.wait(timeout=5)


def run_pty(
    cmd: list[str],
    timeout: int = 300,
    interact=None,
    echo: bool = True,
    idle_timeout: int | None = None,
) -> tuple[int, str]:
    """Run an interactive PTY command with both max wall-clock and idle-stall detection.

    Keeps legitimately slow I/O alive as long as output continues arriving, while
    catching deadlocks when output stalls for `idle_timeout` seconds.
    """
    eff_idle = idle_timeout if idle_timeout is not None else min(max(timeout // 2, 90), 240)
    master, slave = pty.openpty()
    proc = subprocess.Popen(
        cmd, stdin=slave, stdout=slave, stderr=slave, close_fds=True, start_new_session=True,
    )
    os.close(slave)
    os.set_blocking(master, False)
    sel = selectors.DefaultSelector()
    sel.register(master, selectors.EVENT_READ)
    buf = bytearray()
    t0 = time.monotonic()
    last_io = t0
    state = {"step": 0}
    stopped_early = False
    try:
        while True:
            now = time.monotonic()
            if now - t0 >= timeout:
                raise TimeoutError(f"MAX_TIMEOUT ({timeout}s): {' '.join(cmd)}")
            if now - last_io >= eff_idle:
                raise TimeoutError(f"DEADLOCK/STALL (no output for {eff_idle}s): {' '.join(cmd)}")
            events = sel.select(timeout=0.25)
            if events:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                last_io = time.monotonic()
                buf.extend(chunk)
                if echo:
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.flush()
                if interact is not None and interact(master, bytes(buf), state):
                    stopped_early = True
                    break
            if proc.poll() is not None and not events:
                break
        if stopped_early:
            rc = 0
        else:
            rc = proc.wait(timeout=5) if proc.poll() is None else proc.returncode
    finally:
        sel.close()
        os.close(master)
        _terminate_pg(proc)
    return rc, buf.decode("utf-8", errors="replace")


def run_with_heartbeat(
    cmd: list[str],
    cwd: pathlib.Path | None = None,
    env: dict[str, str] | None = None,
    idle_timeout: int = 360,
    max_timeout: int = 2400,
    heartbeat_sec: int = 60,
    label: str = "",
) -> int:
    """Execute a subprocess with live output streaming, heartbeat logs, and deadlock watchdog."""
    tag = label or (cmd[0] if cmd else "cmd")
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
        start_new_session=True,
    )
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    os.set_blocking(fd, False)
    sel = selectors.DefaultSelector()
    sel.register(fd, selectors.EVENT_READ)
    t0 = time.monotonic()
    last_io = t0
    last_hb = t0
    try:
        while True:
            now = time.monotonic()
            if now - t0 >= max_timeout:
                print(f"[WATCHDOG] MAX_TIMEOUT ({max_timeout}s) exceeded in {tag}", flush=True)
                _terminate_pg(proc)
                return 124
            if now - last_io >= idle_timeout:
                print(
                    f"[WATCHDOG] DEADLOCK/STALL: zero output for {idle_timeout}s in {tag}",
                    flush=True,
                )
                _terminate_pg(proc)
                return 125
            if now - last_hb >= heartbeat_sec:
                print(
                    f"[HEARTBEAT] {tag}: alive elapsed={now - t0:.0f}s idle={now - last_io:.0f}s",
                    flush=True,
                )
                last_hb = now
            events = sel.select(timeout=0.5)
            if events:
                try:
                    data = os.read(fd, 8192)
                except OSError:
                    data = b""
                if not data:
                    if proc.poll() is not None:
                        break
                else:
                    last_io = time.monotonic()
                    sys.stdout.buffer.write(data)
                    sys.stdout.flush()
            elif proc.poll() is not None:
                break
        return proc.wait(timeout=10)
    finally:
        sel.close()
        proc.stdout.close()
        _terminate_pg(proc)
