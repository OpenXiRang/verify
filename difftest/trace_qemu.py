"""Capture exact instruction-by-instruction trace from QEMU 10.2.1 via GDB RSP."""
import pathlib
import socket
import subprocess
import time


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _rsp_pkt(payload: str) -> bytes:
    ck = sum(payload.encode("ascii")) & 0xFF
    return f"${payload}#{ck:02x}".encode("ascii")


def _rsp_recv(sock: socket.socket) -> str:
    buf = bytearray()
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf.extend(chunk)
        s = buf.decode("ascii", errors="ignore")
        if "#" in s:
            idx = s.rfind("#")
            if len(s) >= idx + 3:
                sock.sendall(b"+")
                start = s.find("$")
                return s[start + 1:idx] if start >= 0 else ""
    return ""


def _parse_regs_le32(hex_str: str) -> list[int]:
    regs = []
    for i in range(0, min(len(hex_str), 33 * 8), 8):
        b = bytes.fromhex(hex_str[i:i + 8])
        regs.append(int.from_bytes(b, "little"))
    return regs


def run_qemu_rv32_trace(elf: pathlib.Path, halt_pc: int, max_steps: int = 500) -> list[dict]:
    port = _free_port()
    proc = subprocess.Popen(
        [
            "qemu-system-riscv32", "-M", "virt", "-bios", "none", "-nographic",
            "-kernel", str(elf), "-S", "-gdb", f"tcp:127.0.0.1:{port}",
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    commits = []
    try:
        sock = None
        for _ in range(50):
            try:
                sock = socket.create_connection(("127.0.0.1", port), timeout=5)
                break
            except OSError:
                time.sleep(0.05)
        assert sock is not None, "Failed to connect to QEMU GDB stub"
        with sock:
            sock.sendall(_rsp_pkt("qSupported"))
            _rsp_recv(sock)
            sock.sendall(_rsp_pkt("g"))
            prev = _parse_regs_le32(_rsp_recv(sock))
            # Advance from QEMU reset vec (0x1000) to 0x80000000
            for _ in range(20):
                if prev[32] == 0x80000000:
                    break
                sock.sendall(_rsp_pkt("s"))
                _rsp_recv(sock)
                sock.sendall(_rsp_pkt("g"))
                prev = _parse_regs_le32(_rsp_recv(sock))
            assert prev[32] == 0x80000000, f"QEMU did not reach 0x80000000 (pc=0x{prev[32]:x})"

            for _ in range(max_steps):
                pc = prev[32]
                if pc == halt_pc:
                    break
                sock.sendall(_rsp_pkt("s"))
                _rsp_recv(sock)
                sock.sendall(_rsp_pkt("g"))
                cur = _parse_regs_le32(_rsp_recv(sock))
                rd = 0
                wdata = 0
                for r in range(1, 32):
                    if cur[r] != prev[r]:
                        rd = r
                        wdata = cur[r]
                commits.append({"pc": pc, "rd": rd, "wdata": wdata})
                prev = cur
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    return commits
