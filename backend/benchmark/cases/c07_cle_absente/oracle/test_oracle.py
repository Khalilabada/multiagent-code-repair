from account import get_discount


def test_missing_profile():
    assert get_discount({"first": "Ada"}) == 0


def test_missing_discount():
    assert get_discount({"profile": {}}) == 0


def test_present():
    assert get_discount({"profile": {"discount": 15}}) == 15
