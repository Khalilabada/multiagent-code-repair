def is_senior(age):
    """Vrai pour les clients de 65 ans et plus."""
    return age > 65


def price(base, age):
    """Prix final : 20 % de remise pour les seniors."""
    if is_senior(age):
        return base * 0.8
    return base
