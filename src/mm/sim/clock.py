"""Deterministic discrete-event clock (integer nanoseconds)."""
from __future__ import annotations

import heapq
from collections.abc import Callable


class Clock:
    def __init__(self) -> None:
        self.now_ns = 0
        self._seq = 0
        self._queue: list[tuple[int, int, Callable[[], None]]] = []
        self.events_processed = 0

    def schedule(self, t_ns: int, fn: Callable[[], None]) -> None:
        if t_ns < self.now_ns:
            raise ValueError(f"cannot schedule in the past: {t_ns} < {self.now_ns}")
        self._seq += 1  # unique, so ties break by scheduling order
        heapq.heappush(self._queue, (t_ns, self._seq, fn))

    def run_until(self, t_end_ns: int) -> None:
        queue = self._queue
        while queue and queue[0][0] <= t_end_ns:
            t_ns, _, fn = heapq.heappop(queue)
            self.now_ns = t_ns
            self.events_processed += 1
            fn()
        self.now_ns = max(self.now_ns, t_end_ns)
