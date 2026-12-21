# Comparaison local vs cloud

Jeu de 8 taches verifiables automatiquement (classification : categorie exacte ; patch : code execute contre des assertions).
Cout equivalent = tokens x prix de reference (3.0 $/M entree, 15.0 $/M sortie) : ce que couterait le meme usage chez un cloud payant.

| Palier | Reussite | Temps total (s) | Temps moyen (s) | Tokens in/out | Cout paye ($) | Cout equivalent ($) |
|---|---|---|---|---|---|---|
| local | 6/8 (75%) | 34.34 | 4.29 | 757/155 | 0.0 | 0.004596 |
| cloud | 8/8 (100%) | 4.79 | 0.6 | 780/169 | 0.0 | 0.004875 |

## Detail par tache

| Tache | local | cloud |
|---|---|---|
| cls-eval | OK (2.96s) | OK (0.55s) |
| cls-open | ECHEC (12.4s) | OK (0.75s) |
| cls-none | OK (2.83s) | OK (0.6s) |
| cls-unused | ECHEC (2.84s) | OK (0.55s) |
| patch-avg | OK (3.46s) | OK (0.62s) |
| patch-mutable | OK (3.59s) | OK (0.6s) |
| patch-offbyone | OK (3.13s) | OK (0.57s) |
| patch-is | OK (3.12s) | OK (0.54s) |
