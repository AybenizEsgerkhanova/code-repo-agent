from dslib import BST


def build(values):
    t = BST()
    for v in values:
        t.insert(v)
    return t


def test_insert_and_inorder_sorted():
    t = build([5, 3, 8, 1, 4, 9])
    assert t.inorder() == [1, 3, 4, 5, 8, 9]
    assert len(t) == 6


def test_duplicates_ignored():
    t = build([2, 2, 2])
    assert len(t) == 1


def test_contains_present_values():
    t = build([5, 3, 8, 1, 4, 9])
    for v in [5, 3, 8, 1, 4, 9]:
        assert t.contains(v), v


def test_contains_absent_values():
    t = build([5, 3, 8])
    assert not t.contains(7)
    assert not BST().contains(1)


def test_height_empty_and_single():
    assert BST().height() == 0
    assert build([1]).height() == 1


def test_height_degenerate_chain():
    assert build([1, 2, 3, 4]).height() == 4
