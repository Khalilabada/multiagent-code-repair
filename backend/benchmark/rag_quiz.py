"""Note la recherche RAG : la bonne fiche sort-elle dans les 2 premières (nombre injecté dans le prompt de réparation) ?

Les questions décrivent le SYMPTÔME sans reprendre le titre de la fiche. Les questions « None » n'ont pas de fiche :
le RAG devrait ne rien renvoyer. Aucun appel LLM. Lancer : python benchmark/rag_quiz.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

QUESTIONS = [
    ("La liste garde les éléments ajoutés par l'appel précédent de la fonction", {"KB-PY-001"}),
    ("open() est appelé mais le fichier n'est jamais fermé si une exception survient", {"KB-PY-002", "KB-PY-018"}),
    ("if x == None retourne un résultat inattendu avec un tableau numpy", {"KB-PY-003", "KB-PY-016"}),
    ("Tous les callbacks créés dans le for utilisent la dernière valeur de i", {"KB-PY-005"}),
    ("requests.get bloque le programme pour toujours quand le serveur ne répond pas", {"KB-PY-021"}),
    ("Un utilisateur peut exécuter du code Python en envoyant du texte évalué par la calculatrice", {"KB-PY-023"}),
    ("cursor.execute(\"SELECT * FROM users WHERE name = '\" + name + \"'\")", {"KB-PY-028", "KB-SEC-001"}),
    ("Des éléments sont sautés car on supprime dans la liste qu'on est en train de parcourir", {"KB-PY-041"}),
    ("0.1 + 0.2 == 0.3 renvoie False", {"KB-PY-043"}),
    ("Changer la sous-liste de la copie change aussi l'original", {"KB-PY-042"}),
    ("La clé API est écrite directement dans le fichier source", {"KB-PY-020"}),
    ("os.system ou subprocess lance une commande contenant une saisie utilisateur", {"KB-PY-027"}),
    ("La moyenne est arrondie vers le bas à cause de //", {"KB-PY-044"}),
    ("verify=False dans l'appel HTTPS", {"KB-PY-031"}),
    ("random.random() sert à créer un jeton de session", {"KB-PY-025"}),
    ("yaml.load(contenu) sur un fichier reçu d'un client", {"KB-PY-026"}),
    ("Le mot de passe est haché avec md5", {"KB-PY-024"}),
    ("L'erreur est avalée par except Exception: pass et personne ne la voit", {"KB-PY-008"}),
    ("nom.strip('.txt') enlève aussi des lettres du nom", {"KB-PY-033"}),
    ("NameError : le module json est utilisé sans être importé", {"KB-PY-013"}),
    ("Toutes les instances de la classe partagent la même liste", {"KB-PY-032"}),
    ("pickle.loads sur des données venues du réseau", {"KB-PY-022"}),
    ("Le return du finally fait disparaître l'exception", {"KB-PY-010"}),
    ("if type is 'admin' compare avec is une chaîne", {"KB-PY-017"}),
    ("Le serveur écoute sur 0.0.0.0", {"KB-PY-030"}),
    ("La boucle s'arrête un élément trop tôt", None),
    ("Le délai entre deux dates ignore les jours", None),
    ("Le filtre inverse les conditions et garde les mauvais clients", None),
    ("int(texte) plante sur une chaîne non numérique", None),
    ("Division par zéro quand la liste est vide", None),
    ("La remise s'applique à partir de 65 ans mais le code teste > 65", None),
    ("La fonction oublie de retourner le dernier groupe d'éléments", None),
]


def score(retrieve) -> dict:
    """retrieve(question) -> [identifiants de fiches], la plus proche d'abord."""
    first = second = known = noise = unknown = 0
    missed = []
    for question, expected in QUESTIONS:
        ids = list(retrieve(question))[:2]
        if expected is None:
            unknown += 1
            noise += bool(ids)
            continue
        known += 1
        first += bool(ids and ids[0] in expected)
        if expected & set(ids):
            second += 1
        else:
            missed.append((question, ids))
    return {"questions": known, "bonne_fiche_en_1er": first, "bonne_fiche_dans_les_2": second,
            "sans_fiche": unknown, "fiche_hors_sujet_donnee": noise, "ratees": missed}


if __name__ == "__main__":
    from rag.retriever import StaticRAGRetriever
    rag = StaticRAGRetriever()
    result = score(lambda q: [d["metadata"].get("doc_id") or d.get("id") for d in rag.retrieve(query=q, language="python", n_results=2)])
    for key, value in result.items():
        print(f"{key:<26} {value}")
