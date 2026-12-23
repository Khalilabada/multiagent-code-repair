---
description: Cherche de vrais bugs dans un fichier Python et prouve chaque correction (sans quota d'API)
argument-hint: <chemin absolu du dépôt> <fichier> [lignes a à b]
model: opus
---
Cherche de vrais bugs ici : $ARGUMENTS

Lis le code au plus 150 lignes à la fois, puis travaille fonction par fonction. Ne survole pas : un code connu ou très utilisé contient aussi des bugs.

1. **Contrat** : ce que promettent le nom, la docstring, les commentaires, les messages d'erreur, les tests du dépôt et la fonction standard imitée.
2. **Cas limites**, sous deux angles :
   - par le contrat : vide, un seul élément, 0, valeur égale à la limite, plus d'éléments que prévu, argument optionnel fourni ou absent,
     combinaisons d'arguments ;
   - par le code : pour CHAQUE condition, comparaison, valeur par défaut, indice, boucle, expression régulière et appel, cherche une entrée
     valide mais inhabituelle (type, contenu, ordre, format) qui rend cette ligne fausse.
3. **Exécution** : écris ces cas dans un seul fichier pytest, un test par cas, et lance-le avec l'outil MCP `run_tests` (`workspace` = le
   dépôt, `test_code` = le fichier). La valeur attendue de chaque test vient du contrat, jamais de la lecture du code. Tu n'as pas le droit
   de conclure « aucun bug » sans avoir exécuté au moins 5 cas par fonction publique, sous les deux angles.
4. **Tri** : chaque test en échec est un écart. Il vient du test (corrige-le) ou du code (candidat). N'excuse jamais un écart parce que
   « l'original est écrit comme ça » : seuls la documentation ou un test du dépôt peuvent l'excuser.
5. **Preuve** : pour chaque candidat, appelle l'outil MCP `prove_fix` avec le test et une correction minimale. Au plus 3 essais par candidat.
   Si la réponse commence par CONFLIT et que le test cassé exige lui-même le comportement signalé, garde le cas : l'utilisateur tranchera.
6. **Deuxième passage** : relis les lignes qu'aucun cas n'a mises en défaut et exécute un second fichier avec des cas différents.

N'invente pas de bug : une entrée que le contrat interdit ou un simple choix de style n'en sont pas.

Termine par une liste : **prouvé** (ligne, entrée, obtenu, attendu, et d'où vient la valeur attendue), puis **conflit à trancher** (test du dépôt en cause),
puis **à vérifier** (non prouvé).
Ne modifie aucun fichier du dépôt sans l'accord de l'utilisateur.
