"""Send the parts of one file with a few uploads at the same time, and estimate the time left.

Parallel uploads only help when a single connection does not fill the line (long distance to Telegram). Starts are still
spaced by `pause` seconds, and every «too many requests» answer from Telegram removes one parallel upload.
Plain daemon threads, not a thread pool: a pool would keep the app from quitting until its uploads finished.
"""
from __future__ import annotations

import collections
import queue
import threading
import time
from typing import Callable, Optional

MAX_WORKERS = 4


class Aborted(Exception):
    """Raised inside an upload thread to stop it: another part failed, or the app is closing."""


class Meter:
    """Speed over the last minute, from the running total of bytes handed to the network."""

    WINDOW = 60.0
    MIN_SPAN = 5.0  # less data than this and the estimate would jump around

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._sent = 0
        self._samples: collections.deque = collections.deque([(clock(), 0)])
        self._lock = threading.Lock()

    def add(self, count: int) -> None:
        with self._lock:
            self._sent += max(count, 0)

    def rate(self) -> Optional[float]:
        """Bytes per second, or None while it is too early to say."""
        with self._lock:
            now = self._clock()
            self._samples.append((now, self._sent))
            while len(self._samples) > 2 and now - self._samples[1][0] >= self.WINDOW:
                self._samples.popleft()
            then, sent = self._samples[0]
            if now - then < self.MIN_SPAN or self._sent == sent:
                return None
            return (self._sent - sent) / (now - then)


def send_all(items: list, send: Callable, *, workers: int, pause: float, stop: threading.Event,
             throttled: Callable[[], int] = lambda: 0, on_done: Callable = lambda index, result: None,
             tick: Callable[[], None] = lambda: None) -> None:
    """Call `send(index, item, check)` for every item. `check()` raises Aborted when the upload must stop.
    `on_done` and `tick` run on the calling thread. The first failure stops the others and is raised here."""
    limit = max(1, min(int(workers), MAX_WORKERS))
    finished: "queue.Queue[tuple]" = queue.Queue()
    abort = threading.Event()
    running: dict = {}
    waiting = collections.deque(enumerate(items))
    last_start: Optional[float] = None
    seen = throttled()

    def check() -> None:
        if abort.is_set() or stop.is_set():
            raise Aborted()

    def work(index: int, item) -> None:
        try:
            finished.put((index, send(index, item, check), None))
        except BaseException as error:  # handed to the calling thread
            finished.put((index, None, error))

    try:
        while waiting or running:
            if stop.is_set():
                raise Aborted()
            if waiting and len(running) < limit and (last_start is None or time.monotonic() - last_start >= pause):
                index, item = waiting.popleft()
                thread = threading.Thread(target=work, args=(index, item), name=f"upload-{index + 1}", daemon=True)
                running[index] = thread
                last_start = time.monotonic()
                thread.start()
                continue
            try:
                index, result, error = finished.get(timeout=min(max(pause, 0.02), 0.25))
            except queue.Empty:
                pass
            else:
                running.pop(index)
                if error is not None:
                    raise error
                on_done(index, result)
            now_throttled = throttled()
            if now_throttled > seen:
                limit = max(1, limit - 1)
                seen = now_throttled
            tick()
    finally:
        abort.set()
        for thread in running.values():
            thread.join(timeout=10)
