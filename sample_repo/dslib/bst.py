"""Unbalanced binary search tree of comparable values (no duplicates)."""


class _Node:
    __slots__ = ("value", "left", "right")

    def __init__(self, value):
        self.value = value
        self.left = None
        self.right = None


class BST:
    def __init__(self):
        self._root = None
        self._size = 0

    def insert(self, value):
        """Insert value; duplicates are ignored."""
        if self._root is None:
            self._root = _Node(value)
            self._size = 1
            return
        node = self._root
        while True:
            if value == node.value:
                return
            if value < node.value:
                if node.left is None:
                    node.left = _Node(value)
                    self._size += 1
                    return
                node = node.left
            else:
                if node.right is None:
                    node.right = _Node(value)
                    self._size += 1
                    return
                node = node.right

    def contains(self, value):
        node = self._root
        while node is not None:
            if value == node.value:
                return True
            if value > node.value:
                node = node.left
            else:
                node = node.right
        return False

    def height(self):
        """Number of nodes on the longest root-to-leaf path. Empty tree -> 0."""
        def _h(node):
            if node is None:
                return 0
            return 1 + max(_h(node.left), _h(node.right))

        if self._root is None:
            return 0
        return _h(self._root) - 1

    def inorder(self):
        result = []

        def _walk(node):
            if node is None:
                return
            _walk(node.left)
            result.append(node.value)
            _walk(node.right)

        _walk(self._root)
        return result

    def __len__(self):
        return self._size
