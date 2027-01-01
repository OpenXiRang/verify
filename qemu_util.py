"""Shared QEMU / subprocess runner with liveness heartbeat and deadlock detection."""
import os
import pathlib
try:
    import pty
except ImportError:
    pty = None  # type: ignore[assignment]
import re
import selectors
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request


def _verify_archive(path: pathlib.Path) -> None:
    if path.name.endswith((".gz", ".tgz")) and shutil.which("gzip"):
        subprocess.run(["gzip", "-t", str(path)], check=True, capture_output=True)


def download(url: str, dest: pathlib.Path, timeout: int = 120, headers: dict[str, str] | None = None) -> pathlib.Path:
    if dest.exists() and dest.stat().st_size > 0:
        try:
            _verify_archive(dest)
            return dest
        except (subprocess.CalledProcessError, OSError) as exc:
            print(f"Cached file {dest} failed integrity check ({exc}), re-downloading...", flush=True)
            dest.unlink(missing_ok=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    print(f"Downloading {url} -> {dest}", flush=True)
    last_err: Exception | None = None
    for attempt in range(1, 6):
        try:
            req_headers = {"User-Agent": "OpenXiRang-Verify/1.0"}
            if headers:
                req_headers.update(headers)
            offset = tmp.stat().st_size if tmp.exists() else 0
            if offset > 0:
                req_headers["Range"] = f"bytes={offset}-"
            req = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                if status == 206 and offset > 0:
                    cr = resp.headers.get("Content-Range", "")
                    m = re.search(r"/(\d+)$", cr)
                    expected = int(m.group(1)) if m else None
                    mode = "ab"
                    downloaded = offset
                else:
                    cl = resp.headers.get("Content-Length")
                    expected = int(cl) if (cl and cl.isdigit()) else None
                    offset = 0
                    mode = "wb"
                    downloaded = 0
                last_log = time.monotonic()
                with open(tmp, mode) as out:
                    while True:
                        blk = resp.read(65536)
                        if not blk:
                            break
                        out.write(blk)
                        downloaded += len(blk)
                        now = time.monotonic()
                        if now - last_log >= 15.0:
                            print(f"  ... {downloaded / (1024 * 1024):.1f} MiB downloaded", flush=True)
                            last_log = now
                if expected is not None and downloaded < expected:
                    raise OSError(f"Incomplete read: {downloaded}/{expected} bytes")
            try:
                _verify_archive(tmp)
            except (subprocess.CalledProcessError, OSError) as exc:
                tmp.unlink(missing_ok=True)
                raise OSError(f"Archive integrity check failed: {exc}") from exc
            tmp.replace(dest)
            return dest
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code == 416 and tmp.exists():
                try:
                    _verify_archive(tmp)
                    tmp.replace(dest)
                    return dest
                except (subprocess.CalledProcessError, OSError):
                    tmp.unlink(missing_ok=True)
            elif exc.code in (404, 403, 410):
                tmp.unlink(missing_ok=True)
                break
        except Exception as exc:
            last_err = exc
        if attempt < 5:
            print(f"Download attempt {attempt} failed ({last_err}), retrying...", flush=True)
            time.sleep(2 * attempt)
    tmp.unlink(missing_ok=True)
    raise RuntimeError(f"Failed to download {url}: {last_err}")


def _terminate_pg(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if hasattr(os, "killpg"):
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except OSError:
            proc.terminate()
    else:
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if hasattr(os, "killpg"):
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except OSError:
                proc.kill()
        else:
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
    if pty is None:
        raise RuntimeError("run_pty requires POSIX pty")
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
    if sys.platform == "win32":
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd) if cwd else None,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
        )
        assert proc.stdout is not None
        t0 = time.monotonic()
        state = {"last_io": t0, "eof": False}

        def _reader() -> None:
            try:
                while True:
                    data = proc.stdout.read(4096)
                    if not data:
                        break
                    state["last_io"] = time.monotonic()
                    sys.stdout.buffer.write(data)
                    sys.stdout.flush()
            finally:
                state["eof"] = True

        rt = threading.Thread(target=_reader, daemon=True)
        rt.start()
        last_hb = t0
        try:
            while not state["eof"]:
                now = time.monotonic()
                if now - t0 >= max_timeout:
                    print(f"[WATCHDOG] MAX_TIMEOUT ({max_timeout}s) exceeded in {tag}", flush=True)
                    _terminate_pg(proc)
                    return 124
                if now - state["last_io"] >= idle_timeout:
                    print(f"[WATCHDOG] DEADLOCK/STALL: zero output for {idle_timeout}s in {tag}", flush=True)
                    _terminate_pg(proc)
                    return 125
                if now - last_hb >= heartbeat_sec:
                    print(f"[HEARTBEAT] {tag}: alive elapsed={now - t0:.0f}s idle={now - state['last_io']:.0f}s", flush=True)
                    last_hb = now
                time.sleep(0.25)
            return proc.wait(timeout=10)
        finally:
            proc.stdout.close()
            _terminate_pg(proc)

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
