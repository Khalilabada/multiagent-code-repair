from search import search


def test_case_insensitive():
    assert search(["Paris", "London"], "paris") == ["Paris"]
    assert search(["Paris", "London"], "LON") == ["London"]
