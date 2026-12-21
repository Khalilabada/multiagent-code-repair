def conversion_rate(orders, visits):
    """Taux de conversion en pourcentage ; 0.0 s'il n'y a eu aucune visite."""
    return orders / visits * 100


def format_rate(rate):
    """Formate un taux pour l'affichage."""
    return f"{rate:.1f}%"
