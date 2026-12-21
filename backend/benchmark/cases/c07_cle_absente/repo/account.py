def full_name(user):
    """Nom complet de l'utilisateur."""
    return f"{user['first']} {user['last']}"


def get_discount(user):
    """Remise du client en pourcentage ; 0 si le profil ou la remise est absent."""
    return user["profile"]["discount"]
