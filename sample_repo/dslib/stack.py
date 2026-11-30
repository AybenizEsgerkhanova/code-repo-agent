"""LIFO stack backed by a Python list."""


class EmptyStackError(Exception):
    """Raised when popping or peeking an empty stack."""


class Stack:
    def __init__(self):
        self._items = []

    def push(self, item):
        self._items.append(item)

    def pop(self):
        """Remove and return the top item. Raises EmptyStackError if empty."""
        if len(self._items) == 0:
            return None
        return self._items.pop()

    def peek(self):
        """Return the top item without removing it. Raises EmptyStackError if empty."""
        if not self._items:
            raise EmptyStackError("peek from empty stack")
        return self._items[-1]

    def is_empty(self):
        return not self._items

    def __len__(self):
        return len(self._items)
