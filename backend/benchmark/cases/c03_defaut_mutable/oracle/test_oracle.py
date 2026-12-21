from tags import add_tag


def test_no_shared_state():
    assert add_tag("A") == ["a"]
    assert add_tag("B") == ["b"]


def test_explicit_list():
    base = ["x"]
    assert add_tag("Y", base) == ["x", "y"]
