def page_count(total, page_size):
    """Nombre de pages nécessaires."""
    return -(-total // page_size)


def paginate(items, page, page_size):
    """Retourne les éléments de la page demandée (la première page est la page 1)."""
    start = page * page_size
    return items[start:start + page_size]
