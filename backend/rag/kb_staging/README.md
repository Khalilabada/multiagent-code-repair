# Fiches RAG en attente

- `build_python_kb.py` : génère `python_kb_extra.json` (42 fiches) et vérifie que chaque règle Ruff citée existe.
- `python_kb_benchmark_mirror.json` : 6 fiches de bugs de logique qui reprennent presque les cas de
  `backend/benchmark/`. **Non activées** : les charger rendrait la mesure « avec/sans RAG » invalide
  (fuite d'évaluation). Elles peuvent être activées pour un usage réel, jamais pour évaluer le benchmark.
