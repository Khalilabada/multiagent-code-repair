"""Construit python_kb_extra.json (fiches RAG Python) et vérifie que chaque règle Ruff citée existe."""
import json
import subprocess
import sys
from pathlib import Path

L, S, R, RL, T, ST = "LOGIC_ERROR", "SECURITY", "RUNTIME_ERROR", "RESOURCE_LEAK", "TYPE_ERROR", "STYLE_VIOLATION"
# (règle, type, titre, cause, symptôme, correction, buggy, fixed, explication, source)
E = [
("B008", L, "Appel de fonction dans une valeur par défaut", "L'expression par défaut est évaluée UNE fois à la définition : tous les appels partagent le même résultat (date, objet, compteur).", "Valeur figée au démarrage du programme, identique à chaque appel", "Passer None par défaut et appeler la fonction dans le corps.",
 "def log(msg, ts=datetime.now()):\n    return f\"{ts} {msg}\"", "def log(msg, ts=None):\n    ts = ts or datetime.now()\n    return f\"{ts} {msg}\"", "L'horodatage est calculé à chaque appel.", "Ruff Rule B008 (flake8-bugbear)"),
("B023", L, "Fermeture qui capture une variable de boucle", "Une lambda/fonction interne lit la variable de boucle au moment de l'appel, pas de la création : toutes voient la dernière valeur.", "Toutes les fonctions créées dans la boucle renvoient le même résultat", "Lier la valeur par un argument par défaut ou functools.partial.",
 "fs = [lambda: i for i in range(3)]\n[f() for f in fs]  # [2, 2, 2]", "fs = [lambda i=i: i for i in range(3)]\n[f() for f in fs]  # [0, 1, 2]", "L'argument par défaut fige la valeur courante.", "Ruff Rule B023 (flake8-bugbear)"),
("B904", ST, "raise dans un except sans « from »", "Lever une nouvelle exception dans un bloc except sans `from` mélange les traces et masque la cause réelle.", "Trace Python confuse (« During handling of the above exception »)", "Utiliser `raise NouvelleErreur(...) from err` (ou `from None` pour masquer volontairement).",
 "try:\n    int(s)\nexcept ValueError:\n    raise RuntimeError('bad input')", "try:\n    int(s)\nexcept ValueError as err:\n    raise RuntimeError('bad input') from err", "La cause d'origine est chaînée explicitement.", "Ruff Rule B904 (flake8-bugbear)"),
("E722", R, "Bloc except nu", "`except:` attrape aussi KeyboardInterrupt et SystemExit et masque les vrais bugs.", "Programme impossible à interrompre, erreurs avalées", "Attraper les exceptions précises, ou au minimum `except Exception` avec journalisation.",
 "try:\n    run()\nexcept:\n    pass", "try:\n    run()\nexcept ValueError:\n    logger.exception('run a échoué')", "Seule l'erreur attendue est traitée, et elle est journalisée.", "Ruff Rule E722 / PEP 8"),
("S110", R, "try/except/pass : erreur ignorée en silence", "Une exception est avalée sans trace : impossible de diagnostiquer un échec.", "Comportement incorrect sans aucun message d'erreur", "Journaliser l'exception (logger.exception) ou la traiter explicitement ; ne pas ignorer sans justification.",
 "try:\n    conn.close()\nexcept Exception:\n    pass", "try:\n    conn.close()\nexcept Exception:\n    logger.warning('fermeture impossible', exc_info=True)", "L'incident reste visible dans les journaux. Priorité basse si l'erreur est réellement sans importance (nettoyage).", "Ruff Rule S110 (Bandit B110)"),
("B007", ST, "Variable de boucle non utilisée", "La variable de boucle n'est pas lue dans le corps : souvent un oubli (mauvais nom utilisé).", "Boucle qui ignore l'élément courant", "Renommer en `_` si volontaire, sinon utiliser la variable.",
 "for i in range(3):\n    print('x')", "for _ in range(3):\n    print('x')", "Le `_` signale l'intention.", "Ruff Rule B007 (flake8-bugbear)"),
("B012", L, "return dans un bloc finally", "Un return/break dans finally écrase une exception en cours : l'erreur disparaît.", "Exceptions silencieusement perdues", "Sortir le return du finally.",
 "def f():\n    try:\n        return risky()\n    finally:\n        return None", "def f():\n    try:\n        return risky()\n    finally:\n        cleanup()", "finally ne fait que le nettoyage.", "Ruff Rule B012 (flake8-bugbear)"),
("B015", L, "Comparaison sans effet", "Une comparaison `a == b` utilisée comme instruction ne fait rien ; on voulait affecter ou asserter.", "Valeur jamais modifiée malgré le code apparent", "Remplacer par une affectation ou un assert.",
 "def reset(x):\n    x == 0\n    return x", "def reset(x):\n    x = 0\n    return x", "L'opérateur d'affectation était voulu.", "Ruff Rule B015 (flake8-bugbear)"),
("B018", L, "Expression sans effet", "Une expression inutile (nom, constante, calcul) laissée comme instruction : appel oublié (`f` au lieu de `f()`).", "Fonction jamais exécutée", "Ajouter les parenthèses d'appel ou supprimer la ligne.",
 "def close_all(conns):\n    for c in conns:\n        c.close", "def close_all(conns):\n    for c in conns:\n        c.close()", "La méthode est réellement appelée.", "Ruff Rule B018 (flake8-bugbear)"),
("F821", R, "Nom non défini", "Un identifiant est utilisé sans être défini ni importé (faute de frappe, import oublié).", "NameError à l'exécution", "Importer le module ou définir/corriger le nom.",
 "def token():\n    return secrets.token_hex(8)", "import secrets\n\ndef token():\n    return secrets.token_hex(8)", "L'import manquant est ajouté en tête de fichier.", "Ruff Rule F821 (Pyflakes)"),
("F841", ST, "Variable locale assignée mais jamais utilisée", "Le résultat d'un calcul est stocké puis ignoré : souvent un `return` oublié.", "Résultat du calcul perdu", "Utiliser la variable (return) ou supprimer l'affectation.",
 "def total(xs):\n    s = sum(xs)", "def total(xs):\n    s = sum(xs)\n    return s", "La valeur calculée est renvoyée.", "Ruff Rule F841 (Pyflakes)"),
("F811", L, "Redéfinition d'un nom non utilisé", "Deux fonctions/méthodes ont le même nom : la seconde écrase la première, qui devient du code mort (test jamais exécuté).", "Test ou méthode jamais appelé", "Renommer l'une des deux définitions.",
 "def test_a(): ...\ndef test_a(): ...", "def test_a_cas_nominal(): ...\ndef test_a_cas_limite(): ...", "Les deux sont exécutés.", "Ruff Rule F811 (Pyflakes)"),
("E711", L, "Comparaison à None avec == ", "`== None` appelle __eq__, qui peut être redéfini ; `is None` teste l'identité.", "Comportement incorrect avec numpy/pandas ou __eq__ personnalisé", "Utiliser `is None` / `is not None`.",
 "if value == None:\n    value = 0", "if value is None:\n    value = 0", "Test d'identité, fiable.", "Ruff Rule E711 / PEP 8"),
("F632", L, "Comparaison de littéral avec « is »", "`is` compare l'identité, pas la valeur : le résultat dépend de l'implémentation de CPython.", "Condition parfois fausse pour des valeurs égales", "Utiliser == pour comparer des valeurs.",
 "if status is 'ok':\n    run()", "if status == 'ok':\n    run()", "Comparaison de valeur.", "Ruff Rule F632 (Pyflakes)"),
("SIM115", RL, "Fichier ouvert sans gestionnaire de contexte", "`open()` sans `with` : le descripteur reste ouvert si une exception survient avant close().", "Fuite de descripteurs de fichiers, fichier verrouillé sous Windows", "Utiliser `with open(...) as f:`.",
 "f = open(path)\ndata = f.read()\nf.close()", "with open(path) as f:\n    data = f.read()", "Fermeture garantie même en cas d'erreur.", "Ruff Rule SIM115 (flake8-simplify)"),
("S101", S, "assert utilisé pour valider une entrée", "Les assert sont supprimés avec `python -O` : une validation par assert disparaît en production.", "Contrôle d'accès ou de données contourné en mode optimisé", "Lever une exception explicite (ValueError, PermissionError).",
 "def pay(amount):\n    assert amount > 0\n    ...", "def pay(amount):\n    if amount <= 0:\n        raise ValueError('montant invalide')\n    ...", "Le contrôle reste actif quel que soit le mode d'exécution.", "Ruff Rule S101 (Bandit B101)"),
("S105", S, "Mot de passe ou secret codé en dur", "Un secret dans le code source finit dans le dépôt et les journaux.", "Fuite d'identifiants via Git", "Lire le secret depuis une variable d'environnement ou un gestionnaire de secrets.",
 "PASSWORD = 'hunter2'", "import os\nPASSWORD = os.environ['APP_PASSWORD']", "Le secret n'est plus versionné.", "Ruff Rule S105 (Bandit B105)"),
("S113", R, "Requête HTTP sans timeout", "requests attend indéfiniment par défaut : un serveur lent bloque le programme.", "Programme gelé, threads épuisés", "Toujours passer timeout=...",
 "r = requests.get(url)", "r = requests.get(url, timeout=10)", "Le blocage est borné.", "Ruff Rule S113 (Bandit B113)"),
("S301", S, "Désérialisation avec pickle", "pickle.loads exécute du code arbitraire contenu dans des données non fiables.", "Exécution de code à distance", "Utiliser JSON ou un format sûr pour les données externes.",
 "obj = pickle.loads(request.data)", "obj = json.loads(request.data)", "JSON ne peut pas exécuter de code.", "Ruff Rule S301 (Bandit B301) / CWE-502"),
("S307", S, "Usage de eval()", "eval exécute n'importe quelle expression Python fournie en entrée.", "Injection de code", "Utiliser ast.literal_eval pour des littéraux, ou un analyseur dédié.",
 "value = eval(user_input)", "import ast\nvalue = ast.literal_eval(user_input)", "Seuls les littéraux sont acceptés.", "Ruff Rule S307 (Bandit B307) / CWE-95"),
("S324", S, "Hachage faible (MD5/SHA-1) pour la sécurité", "MD5 et SHA-1 sont cassés pour les mots de passe et les signatures.", "Mots de passe facilement retrouvables", "Utiliser hashlib.sha256 pour l'intégrité, et bcrypt/argon2/scrypt pour les mots de passe.",
 "h = hashlib.md5(pw.encode()).hexdigest()", "h = hashlib.sha256(pw.encode()).hexdigest()", "Pour les mots de passe, préférer un hachage lent salé.", "Ruff Rule S324 (Bandit B324) / CWE-327"),
("S311", S, "Générateur pseudo-aléatoire non cryptographique", "random n'est pas sûr pour des jetons, mots de passe ou clés. Ce n'est PAS un défaut pour des données de simulation, de test ou d'affichage.", "Jetons prévisibles (uniquement si usage de sécurité)", "Pour la sécurité : module secrets. Pour la simulation : ignorer la règle (noqa).",
 "token = ''.join(random.choice(chars) for _ in range(16))", "import secrets\ntoken = ''.join(secrets.choice(chars) for _ in range(16))", "secrets utilise une source cryptographique.", "Ruff Rule S311 (Bandit B311) / CWE-330"),
("S506", S, "yaml.load non sûr", "yaml.load avec le chargeur par défaut peut instancier des objets Python arbitraires.", "Exécution de code via un fichier YAML", "Utiliser yaml.safe_load.",
 "cfg = yaml.load(text)", "cfg = yaml.safe_load(text)", "Seuls les types YAML standard sont construits.", "Ruff Rule S506 (Bandit B506) / CWE-502"),
("S602", S, "subprocess avec shell=True", "Une commande construite depuis une entrée utilisateur permet l'injection de commandes shell.", "Exécution de commandes arbitraires", "Passer une liste d'arguments sans shell=True.",
 "subprocess.run(f'ls {path}', shell=True)", "subprocess.run(['ls', path], check=True)", "Aucun interpréteur shell n'interprète l'entrée.", "Ruff Rule S602 (Bandit B602) / CWE-78"),
("S608", S, "Requête SQL construite par concaténation", "Insérer des valeurs dans une chaîne SQL ouvre la porte à l'injection SQL.", "Lecture ou destruction de données", "Utiliser des requêtes paramétrées.",
 "cur.execute(f\"SELECT * FROM users WHERE id = {uid}\")", "cur.execute('SELECT * FROM users WHERE id = ?', (uid,))", "Le pilote échappe la valeur.", "Ruff Rule S608 (Bandit B608) / CWE-89"),
("S108", S, "Fichier temporaire à un chemin prévisible", "Un nom fixe dans /tmp permet des attaques par lien symbolique ou des collisions.", "Écrasement ou lecture de fichiers par un autre utilisateur", "Utiliser le module tempfile.",
 "path = '/tmp/data.txt'", "import tempfile\nwith tempfile.NamedTemporaryFile() as f:\n    ...", "Nom unique et permissions restreintes.", "Ruff Rule S108 (Bandit B108) / CWE-377"),
("S104", S, "Écoute sur toutes les interfaces", "Lier un serveur à 0.0.0.0 l'expose au réseau entier.", "Service interne accessible depuis l'extérieur", "Écouter 127.0.0.1 en local, ou restreindre via pare-feu/proxy.",
 "app.run(host='0.0.0.0')", "app.run(host='127.0.0.1')", "Accès limité à la machine locale.", "Ruff Rule S104 (Bandit B104)"),
("S501", S, "Vérification TLS désactivée", "verify=False accepte n'importe quel certificat : attaque de l'homme du milieu.", "Interception des échanges HTTPS", "Garder verify=True (défaut) et configurer la CA si besoin.",
 "requests.get(url, verify=False, timeout=10)", "requests.get(url, timeout=10)", "Le certificat est contrôlé.", "Ruff Rule S501 (Bandit B501) / CWE-295"),
("RUF012", L, "Attribut de classe mutable partagé", "Une liste/dict définie au niveau de la classe est partagée par toutes les instances.", "Données qui « fuient » d'une instance à l'autre", "Créer l'objet dans __init__ (ou utiliser ClassVar si le partage est voulu).",
 "class Cart:\n    items = []", "class Cart:\n    def __init__(self):\n        self.items = []", "Chaque instance a sa propre liste.", "Ruff Rule RUF012"),
("B005", L, "strip() avec une chaîne multi-caractères", "strip/lstrip/rstrip prennent un ENSEMBLE de caractères, pas un préfixe/suffixe.", "Caractères supprimés en trop (« abcba ».strip('ab') donne 'c')", "Utiliser removeprefix/removesuffix (Python 3.9+).",
 "name = filename.strip('.txt')", "name = filename.removesuffix('.txt')", "Seul le suffixe exact est retiré.", "Ruff Rule B005 (flake8-bugbear)"),
("DTZ005", L, "datetime.now() sans fuseau horaire", "Un datetime « naïf » dépend du fuseau de la machine : comparaisons et sérialisations ambiguës.", "Écarts horaires entre serveurs, erreurs à l'heure d'été", "Utiliser datetime.now(timezone.utc).",
 "created = datetime.now()", "from datetime import timezone\ncreated = datetime.now(timezone.utc)", "L'heure est non ambiguë (UTC).", "Ruff Rule DTZ005 (flake8-datetimez)"),
("E731", ST, "Lambda affectée à un nom", "Une lambda nommée perd son nom dans les traces et ne peut pas avoir de docstring.", "Traces d'erreur peu lisibles", "Définir une fonction avec def.",
 "square = lambda x: x * x", "def square(x):\n    return x * x", "La fonction est nommée dans les traces.", "Ruff Rule E731 / PEP 8"),
# --- Bugs de logique sans règle de linter (le LLM doit les trouver par raisonnement) ---
("", L, "Décalage d'indice (off-by-one) dans une pagination", "Une page numérotée à partir de 1 est traitée comme un indice à partir de 0 : la première page saute des éléments.", "Premier élément manquant, dernière page vide ou en trop", "Convertir : début = (page - 1) * taille.",
 "def paginate(items, page, size):\n    start = page * size\n    return items[start:start + size]", "def paginate(items, page, size):\n    start = (page - 1) * size\n    return items[start:start + size]", "La page 1 commence à l'indice 0.", "Erreur classique de décalage d'indice (off-by-one)"),
("", R, "Division par zéro non gardée", "Un dénominateur calculé (nombre de visites, longueur d'une liste) peut valoir 0.", "ZeroDivisionError à l'exécution", "Tester le dénominateur et renvoyer une valeur par défaut documentée.",
 "def rate(orders, visits):\n    return orders / visits * 100", "def rate(orders, visits):\n    if visits == 0:\n        return 0.0\n    return orders / visits * 100", "Le cas limite est géré explicitement.", "ZeroDivisionError (documentation Python)"),
("", L, "Borne exclue au lieu d'incluse (< au lieu de <=)", "Un seuil décrit « n et plus » mais le code utilise > ou < strict : la valeur frontière est mal classée.", "Clients exactement au seuil traités comme les autres", "Aligner l'opérateur sur la spécification (>= pour « et plus »).",
 "def is_senior(age):\n    return age > 65", "def is_senior(age):\n    return age >= 65", "65 ans est inclus.", "Erreur de condition aux limites (boundary condition)"),
("", L, "Comparaison sensible à la casse là où elle devrait être insensible", "Une recherche compare les chaînes telles quelles : « Paris » ne correspond pas à « paris ».", "Résultats manquants selon la casse saisie", "Normaliser les deux côtés (lower() ou casefold()).",
 "[n for n in names if q in n]", "[n for n in names if q.casefold() in n.casefold()]", "casefold gère aussi les cas Unicode.", "str.casefold (documentation Python)"),
("", R, "KeyError sur une clé de dictionnaire absente", "Accès direct d[\"cle\"] sur des données optionnelles (profil, configuration, réponse d'API).", "KeyError quand une clé manque", "Utiliser d.get(cle, defaut), y compris en cascade pour les dictionnaires imbriqués.",
 "discount = user['profile']['discount']", "discount = user.get('profile', {}).get('discount', 0)", "Les clés absentes donnent 0.", "dict.get (documentation Python)"),
("", L, "Modification d'une liste pendant son parcours", "Supprimer des éléments d'une liste en la parcourant décale les indices : des éléments sont sautés.", "Certains éléments jamais traités ou supprimés", "Parcourir une copie ou construire une nouvelle liste (compréhension).",
 "for x in items:\n    if x < 0:\n        items.remove(x)", "items = [x for x in items if x >= 0]", "Aucune modification pendant l'itération.", "Python FAQ : modification d'une séquence pendant l'itération"),
("", L, "Copie superficielle d'une structure imbriquée", "copy()/list() ne copient que le premier niveau : les objets internes restent partagés.", "Modifier la copie modifie l'original", "Utiliser copy.deepcopy pour les structures imbriquées.",
 "backup = config.copy()\nbackup['db']['host'] = 'x'", "import copy\nbackup = copy.deepcopy(config)\nbackup['db']['host'] = 'x'", "La copie est totalement indépendante.", "copy.deepcopy (documentation Python)"),
("", L, "Égalité stricte entre flottants", "Les flottants sont approximatifs : 0.1 + 0.2 != 0.3.", "Test d'égalité faux de façon imprévisible", "Comparer avec math.isclose ou une tolérance, ou utiliser Decimal pour l'argent.",
 "if total == 0.3:\n    ok()", "import math\nif math.isclose(total, 0.3):\n    ok()", "Comparaison avec tolérance.", "math.isclose (documentation Python) / PEP 485"),
("", L, "Division entière au lieu de division réelle", "Utiliser // (ou un entier tronqué) là où une valeur décimale est attendue.", "Moyenne ou pourcentage arrondi à l'entier inférieur", "Utiliser / pour la division réelle.",
 "def average(xs):\n    return sum(xs) // len(xs)", "def average(xs):\n    return sum(xs) / len(xs)", "Le résultat garde sa partie décimale.", "PEP 238 (division)"),
("", L, "Dénominateur incorrect dans une moyenne (n+1)", "Un décalage d'un élément dans un calcul statistique (len(xs) + 1) fausse tous les résultats.", "Moyenne systématiquement trop faible", "Diviser exactement par le nombre d'éléments.",
 "def average(xs):\n    return sum(xs) / (len(xs) + 1)", "def average(xs):\n    return sum(xs) / len(xs)", "Dénominateur = nombre d'éléments.", "Erreur de décalage d'indice (off-by-one)"),
]

BASE = 4   # KB-PY-001..003 existent déjà
docs, errors = [], []
for i, (rule, typ, title, cause, sym, fix, buggy, fixed, expl, src) in enumerate(E):
    docs.append({"doc_id": f"KB-PY-{BASE + i:03d}", "language": "python", "defect_type": typ, "linter_rule": rule,
                 "title": title, "cause": cause, "symptoms": [sym], "fix_rule": fix,
                 "examples": [{"description": title, "buggy_code": buggy, "fixed_code": fixed, "explanation": expl}],
                 "source": src, "tags": ["python", typ.lower().replace("_", "-")] + ([rule] if rule else ["logique"])})
    try:
        compile(fixed, "<kb>", "exec")
    except SyntaxError as e:
        if "..." not in fixed:
            errors.append(f"{rule or title}: fixed -> {e.msg}")

for rule in sorted({d["linter_rule"] for d in docs if d["linter_rule"]}):
    r = subprocess.run([sys.executable, "-m", "ruff", "rule", rule], capture_output=True, text=True)
    if r.returncode != 0:
        errors.append(f"règle Ruff inexistante : {rule}")

out = Path(__file__).with_name("python_kb_extra.json")
out.write_text(json.dumps(docs, ensure_ascii=False, indent=2), encoding="utf-8")
print(len(docs), "fiches ;", len({d['linter_rule'] for d in docs if d['linter_rule']}), "règles Ruff vérifiées ;", "ERREURS:" if errors else "aucune erreur")
for e in errors:
    print("  -", e)
