from pricing import is_senior, price


def test_boundary():
    assert is_senior(65) is True
    assert price(100, 65) == 80
