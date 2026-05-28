"""Thread-safe signal queue voi dedup theo TCIN trong cua so 5 phut."""
import queue
import time
import threading
from dataclasses import dataclass, field


@dataclass(order=True)
class Signal:
    # Priority: thoi gian nhan (smaller = earlier = higher priority).
    received_at: float = field(default_factory=time.time)
    tcin: str = ""
    url: str = ""
    source_message: str = ""
    raw_link: str = ""  # link goc tu Discord (co the co tracking)


class SignalQueue:
    def __init__(self, dedup_window_s: float = 300.0):
        self._q: "queue.PriorityQueue[Signal]" = queue.PriorityQueue()
        self._dedup_window_s = dedup_window_s
        self._recent: dict[str, float] = {}  # tcin -> last_seen_ts
        self._lock = threading.Lock()

    def put(self, signal: Signal) -> bool:
        """Returns True if signal added, False if deduped."""
        if not signal.tcin:
            return False
        with self._lock:
            now = time.time()
            # Clean old entries.
            for tcin in list(self._recent.keys()):
                if now - self._recent[tcin] > self._dedup_window_s:
                    del self._recent[tcin]
            if signal.tcin in self._recent:
                return False
            self._recent[signal.tcin] = now
        self._q.put(signal)
        return True

    def get(self, timeout: float | None = None) -> Signal | None:
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def size(self) -> int:
        return self._q.qsize()
