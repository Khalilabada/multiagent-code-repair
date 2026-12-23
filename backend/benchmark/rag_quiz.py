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
    ("int(texte) plante sur une chaîne non numérique", {"KB-PY-051"}),
    ("Division par zéro quand la liste est vide", None),
    ("La remise s'applique à partir de 65 ans mais le code teste > 65", None),
    ("La fonction oublie de retourner le dernier groupe d'éléments", None),
    # Les modèles décrivent souvent les défauts en anglais
    ("The list keeps items added by the previous call of the function", {"KB-PY-001"}),
    ("open() is called but the file is never closed if an exception occurs", {"KB-PY-002", "KB-PY-018"}),
    ("if x == None returns an unexpected result with a numpy array", {"KB-PY-003", "KB-PY-016"}),
    ("All callbacks created in the for loop use the last value of i", {"KB-PY-005"}),
    ("requests.get blocks the program forever when the server does not answer", {"KB-PY-021"}),
    ("A user can execute Python code by sending text evaluated by the calculator", {"KB-PY-023"}),
    ("cursor.execute(\"SELECT * FROM users WHERE name = '\" + name + \"'\")", {"KB-PY-028", "KB-SEC-001"}),
    ("Items are skipped because we remove from the list being iterated", {"KB-PY-041"}),
    ("0.1 + 0.2 == 0.3 returns False", {"KB-PY-043"}),
    ("Changing the nested list of the copy also changes the original", {"KB-PY-042"}),
    ("The API key is written directly in the source file", {"KB-PY-020"}),
    ("os.system or subprocess runs a command containing user input", {"KB-PY-027"}),
    ("The average is rounded down because of //", {"KB-PY-044"}),
    ("verify=False in the HTTPS call", {"KB-PY-031"}),
    ("random.random() is used to create a session token", {"KB-PY-025"}),
    ("yaml.load(content) on a file received from a client", {"KB-PY-026"}),
    ("The password is hashed with md5", {"KB-PY-024"}),
    ("The error is swallowed by except Exception: pass and nobody sees it", {"KB-PY-008"}),
    ("name.strip('.txt') also removes letters of the name", {"KB-PY-033"}),
    ("NameError: the json module is used without being imported", {"KB-PY-013"}),
    ("All instances of the class share the same list", {"KB-PY-032"}),
    ("pickle.loads on data coming from the network", {"KB-PY-022"}),
    ("The return in finally makes the exception disappear", {"KB-PY-010"}),
    ("if type is 'admin' compares a string with is", {"KB-PY-017"}),
    ("The server listens on 0.0.0.0", {"KB-PY-030"}),
    ("The loop stops one element too early", None),
    ("The filter inverts the condition", None),
    ("Division by zero when the list is empty", None),
    ("maxsplit=0 is ignored", None),
    ("The last group is never returned", None),
    ("The date difference ignores days", None),
    ("A falsy key is treated as missing", {"KB-PY-049"}),
    ("UTF-8 BOM is not stripped from the first line", None),
    ("Lowercase keyword is not recognised by the parser", None),
    ("The generator raises when factor is one", None),
    ("The size error message shows the wrong upper bound", None),
    ("La page 1 affiche les éléments de la page 2", None),
    ("Le tri ignore le deuxième critère", None),
    ("The retry counter is never incremented", None),
    ("L'arrondi est fait avant la somme", None),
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
    result = score(lambda q: [d["metadata"].get("doc_id") or d.get("id") for d in rag.retrieve(query=f"LLM_DETECT {q}", language="python", n_results=2)])   # comme les agents
    for key, value in result.items():
        print(f"{key:<26} {value}")
