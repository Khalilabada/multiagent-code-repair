from metrics import conversion_rate


def test_no_visits():
    assert conversion_rate(0, 0) == 0.0
    assert conversion_rate(3, 0) == 0.0
