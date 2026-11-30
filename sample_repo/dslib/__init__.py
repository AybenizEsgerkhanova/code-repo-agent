"""dslib — a small data-structures library used as the agent's practice repository.

WARNING: this package intentionally contains bugs. They are documented (spoilers!)
in ../BUGS.md, which is NOT copied into the agent's workspace.
"""

from .stack import Stack, EmptyStackError
from .queue import Queue, EmptyQueueError
from .bst import BST
from .lru_cache import LRUCache
from .search import binary_search

__all__ = [
    "Stack",
    "EmptyStackError",
    "Queue",
    "EmptyQueueError",
    "BST",
    "LRUCache",
    "binary_search",
]
