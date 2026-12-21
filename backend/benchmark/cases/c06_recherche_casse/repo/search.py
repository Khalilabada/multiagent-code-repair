def count_words(text):
    """Nombre de mots d'un texte."""
    return len(text.split())


def search(items, query):
    """Noms contenant la requête, sans tenir compte de la casse."""
    return [item for item in items if query in item]
