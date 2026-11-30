"""Performance tests. These only fail when an operation has the wrong complexity."""

import time

from dslib import Queue

N = 300_000
LIMIT_SECONDS = 1.0


def test_queue_dequeue_is_constant_time():
    q = Queue()
    for i in range(N):
        q.enqueue(i)
    start = time.perf_counter()
    for _ in range(N):
        q.dequeue()
    elapsed = time.perf_counter() - start
    assert elapsed < LIMIT_SECONDS, (
        f"dequeue of {N} items took {elapsed:.2f}s; expected O(1) per dequeue"
    )
