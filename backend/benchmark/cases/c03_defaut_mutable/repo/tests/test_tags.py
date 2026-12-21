from tags import normalize


def test_normalize():
    assert normalize("  Python ") == "python"
