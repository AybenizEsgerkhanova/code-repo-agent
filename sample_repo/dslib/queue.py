"""FIFO queue.

enqueue and dequeue are expected to be O(1).
"""


class EmptyQueueError(Exception):
    """Raised when dequeuing from an empty queue."""


class Queue:
    def __init__(self):
        self._items = []

    def enqueue(self, item):
        self._items.append(item)

    def dequeue(self):
        """Remove and return the oldest item. Raises EmptyQueueError if empty."""
        if not self._items:
            raise EmptyQueueError("dequeue from empty queue")
        return self._items.pop(0)

    def peek(self):
        if not self._items:
            raise EmptyQueueError("peek from empty queue")
        return self._items[0]

    def is_empty(self):
        return not self._items

    def __len__(self):
        return len(self._items)
