"""Waiting on many thread-pool futures without quadratic cost.

concurrent.futures.wait(FIRST_COMPLETED) in a loop re-registers a waiter on
every pending future each time round, so N futures cost O(N^2) (7.5 s of
pure waiting for 10,000 folders). Here each future puts itself on a queue
once when it finishes, and the caller takes them off in short timed steps so
Ctrl-C (KeyboardInterrupt) is still noticed on every platform.
"""
from __future__ import annotations

import queue
from concurrent.futures import Future
from typing import Iterable, Iterator

WAIT_STEP_S = 0.5


def iter_finished(futures: Iterable[Future], step_s: float = WAIT_STEP_S) -> Iterator[Future]:
    """Yield each future once, as it finishes (completion order, not submit order)."""
    done_q: "queue.SimpleQueue[Future]" = queue.SimpleQueue()
    count = 0
    for fut in futures:
        fut.add_done_callback(done_q.put)     # runs at once when it is already done
        count += 1
    for _ in range(count):
        while True:
            try:
                fut = done_q.get(timeout=step_s)
            except queue.Empty:
                continue                      # a short wait keeps Ctrl-C responsive
            break
        yield fut
