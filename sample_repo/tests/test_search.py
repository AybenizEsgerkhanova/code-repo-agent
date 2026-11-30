from dslib import binary_search


def test_finds_every_element():
    items = [1, 3, 5, 7, 9, 11]
    for i, v in enumerate(items):
        assert binary_search(items, v) == i, v


def test_single_element_list():
    assert binary_search([42], 42) == 0


def test_absent_and_empty():
    assert binary_search([1, 3, 5], 4) == -1
    assert binary_search([], 1) == -1
