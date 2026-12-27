"""An upload speed limit, so a backup does not take the whole line and leave the rest of the house without internet.

The pieces of the file are handed to the network no faster than the chosen rate. All uploads share one limiter, and the
rate is asked again for every piece, so a change in Settings applies to the backup that is already running.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

CHUNK = 16 * 1024  # small pieces keep the flow even; big ones would fill the line in bursts
NIGHT = range(1, 8)  # 01:00 to 07:59, local time


class Limiter:
    def __init__(self, rate: Callable[[], int], clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.rate = rate  # bytes per second, 0 = no limit
        self._clock = clock
        self._sleep = sleep
        self._free_at = 0.0  # when the line is ours again
        self._lock = threading.Lock()

    def wait(self, count: int) -> None:
        """Call before handing `count` bytes to the network."""
        rate = self.rate()
        if rate <= 0 or count <= 0:
            return
        with self._lock:
            now = self._clock()
            start = max(now, self._free_at)
            self._free_at = start + count / rate
        if start > now:
            self._sleep(start - now)
