"""2x2 XY-routed Wormhole Mesh router for OpenXiRang heterogeneous NoC verification."""
import collections
import threading


class Mesh2x2Router:
    """Routes packets across a 2x2 mesh {(0,0),(0,1),(1,0),(1,1)} using deterministic XY routing."""

    def __init__(self) -> None:
        self.queues: dict[tuple[int, int], collections.deque[dict]] = {
            (0, 0): collections.deque(),
            (0, 1): collections.deque(),
            (1, 0): collections.deque(),
            (1, 1): collections.deque(),
        }
        self.cond = threading.Condition()
        self.routed_count = 0
        self.total_hops = 0
        self.max_hops = 0
        self.traces: list[tuple[tuple[int, int], tuple[int, int], list[tuple[int, int]]]] = []

    def send(self, src: tuple[int, int], dst: tuple[int, int], payload: str) -> list[tuple[int, int]]:
        cx, cy = src
        dx, dy = dst
        hops = [(cx, cy)]
        while cx != dx:
            cx += 1 if dx > cx else -1
            hops.append((cx, cy))
        while cy != dy:
            cy += 1 if dy > cy else -1
            hops.append((cx, cy))
        hop_count = len(hops) - 1
        pkt = {"src": src, "dst": dst, "hops": hops, "payload": payload}
        with self.cond:
            self.queues[dst].append(pkt)
            self.routed_count += 1
            self.total_hops += hop_count
            if hop_count > self.max_hops:
                self.max_hops = hop_count
            self.traces.append((src, dst, hops))
            self.cond.notify_all()
        return hops

    def recv(self, node: tuple[int, int], timeout: float = 30.0) -> dict | None:
        with self.cond:
            if not self.queues[node]:
                self.cond.wait(timeout=timeout)
            if self.queues[node]:
                return self.queues[node].popleft()
            return None
