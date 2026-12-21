from search import count_words


def test_count_words():
    assert count_words("un deux trois") == 3
