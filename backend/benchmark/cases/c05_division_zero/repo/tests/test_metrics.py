from metrics import conversion_rate, format_rate


def test_rate():
    assert conversion_rate(5, 50) == 10.0


def test_format():
    assert format_rate(12.345) == "12.3%"
