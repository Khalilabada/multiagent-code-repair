def normalize(tag):
    """Nettoie un tag."""
    return tag.strip().lower()


def add_tag(tag, tags=[]):
    """Ajoute un tag normalisé à la liste fournie (ou à une nouvelle liste)."""
    tags.append(normalize(tag))
    return tags
