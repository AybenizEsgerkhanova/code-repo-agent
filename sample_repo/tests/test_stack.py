import pytest

from dslib import Stack, EmptyStackError


def test_push_pop_lifo_order():
    s = Stack()
    for i in range(3):
        s.push(i)
    assert [s.pop(), s.pop(), s.pop()] == [2, 1, 0]


def test_peek_does_not_remove():
    s = Stack()
    s.push("a")
    assert s.peek() == "a"
    assert len(s) == 1


def test_pop_empty_raises():
    s = Stack()
    with pytest.raises(EmptyStackError):
        s.pop()


def test_peek_empty_raises():
    with pytest.raises(EmptyStackError):
        Stack().peek()


def test_is_empty():
    s = Stack()
    assert s.is_empty()
    s.push(1)
    assert not s.is_empty()
