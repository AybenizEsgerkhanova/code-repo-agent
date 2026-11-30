import pytest

from dslib import Queue, EmptyQueueError


def test_fifo_order():
    q = Queue()
    for i in range(5):
        q.enqueue(i)
    assert [q.dequeue() for _ in range(5)] == [0, 1, 2, 3, 4]


def test_peek():
    q = Queue()
    q.enqueue("x")
    q.enqueue("y")
    assert q.peek() == "x"
    assert len(q) == 2


def test_dequeue_empty_raises():
    with pytest.raises(EmptyQueueError):
        Queue().dequeue()


def test_peek_empty_raises():
    with pytest.raises(EmptyQueueError):
        Queue().peek()
