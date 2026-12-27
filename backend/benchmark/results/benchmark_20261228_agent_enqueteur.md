# Agent Enquêteur : mesure sur 15 vrais bugs (27 et 28/12/2026)

**Décision : non retenu.** Aucun gain démontré : avec Gemini l'écart est faible et instable, avec gpt-oss-120b la mesure est incomplète.

**Question.** Un agent qui cherche, lit et teste dans Docker trouve-t-il plus de vrais bugs qu'une seule réponse de l'IA ?

**Règle de comptage.** Bug trouvé = le test écrit par l'IA est rouge sur l'ancien code et vert sur la correction des auteurs.
L'IA reçoit le morceau de code qui contient le bug, jamais sa description.

| Modèle | Méthode | Enquêtes complètes | Bugs trouvés | Tests rouges mais mauvais | Appels |
|---|---|---|---|---|---|
| gemini-3.5-flash-lite | réponse directe | 15 | 0 | 6 | 15 |
| gemini-3.5-flash-lite | agent | 15 | 2 | 3 | 118 |
| gemini-3.5-flash-lite | agent, 8 cas par test | 15 | 0 | 6 | 120 |
| gemini-3.5-flash-lite | agent + Hypothesis | 15 | 0 | 3 | 125 |
| gpt-oss-120b | réponse directe | 15 | 1 | 6 | 21 |
| gpt-oss-120b | agent, 8 cas par test | 4 | 2 | 2 | 112 |
| gpt-oss-120b | agent + Hypothesis | 6 | 1 | 4 | 351 |

**Limites.**
- 15 bugs : un écart de 1 ou 2 peut venir du hasard. Chaque ligne est un seul passage.
- L'agent a été modifié après lecture des premiers résultats sur ces mêmes bugs.
- gpt-oss-120b : 11 enquêtes sur 15 coupées par les limites gratuites de Groq (8 cas), puis 9 sur 15 même après une reprise (Hypothesis).
  Les scores de l'agent avec ce modèle ne permettent aucune conclusion : les enquêtes qui aboutissent sont surtout les plus courtes.
  Les appels comptent aussi les demandes restées sans réponse.
- Seuil fixé avant l'essai Hypothesis : 5 bugs sur 15. Gemini ne l'atteint pas ; gpt-oss-120b reste non mesuré.

Hypothesis était installé dans une image Docker d'essai, absente du projet. Code : `backend/benchmark/investigator.py`.
Détail de chaque enquête : `benchmark_20261228_agent_enqueteur.json`.
