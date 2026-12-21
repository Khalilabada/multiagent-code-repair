from pricing import price


def test_adult_pays_full_price():
    assert price(100, 30) == 100


def test_old_senior_discount():
    assert price(100, 80) == 80
