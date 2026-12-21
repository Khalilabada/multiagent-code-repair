# Architecture Globale — Multiagent Code Repair System

**Auteurs :** Azza Jaziri & Khalil Ben Abada  
**Version :** 1.0

---

## 1. Vue d'ensemble

Le système est composé de **6 agents spécialisés** coordonnés par un **Orchestrateur central**.  
Chaque agent reçoit un contrat de données Pydantic en entrée et produit un contrat en sortie.

```
URL GitHub
    │
    ▼
[1. Repository Analyzer]  ──► ProjectProfile
    │
    ▼
[2. Detection Agent]  ──► list[DefectCandidate]
    │
    ▼
[3. Analysis Agent]  ──► DefectAnalysis
    │
    ▼
[4. Repair Agent]  ──► RepairPatch
    │
    ▼
[5. Validation Agent]  ──► ValidationResult
    │
    ├── REJECTED ──► retour à [3] (max 3 essais)
    │
    └── ACCEPTED ──► [6. RAG Dynamique] ──► Rapport Final
```

---

## 2. Les 6 Agents & leurs rôles

| # | Agent | Responsable | Entrée | Sortie |
|---|-------|-------------|--------|--------|
| 1 | **Repository Analyzer** | Azza | URL GitHub | `ProjectProfile` |
| 2 | **Detection Agent** | Azza | Code source + Linters | `list[DefectCandidate]` |
| 3 | **Analysis Agent** | Khalil | `DefectCandidate` | `DefectAnalysis` |
| 4 | **Repair Agent** | Khalil | `DefectAnalysis` | `RepairPatch` |
| 5 | **Validation Agent** | Khalil | `RepairPatch` | `ValidationResult` |
| 6 | **Orchestrator** | Khalil | États de tous les agents | Rapport final |

---

## 3. Les 5 Contrats de Données (Pydantic)

```python
ProjectProfile      # Profil du dépôt analysé
DefectCandidate     # Bug détecté (fichier, ligne, type, confiance)
DefectAnalysis      # Cause racine, sévérité, taxonomie
RepairPatch         # Patch Search/Replace + test de reproduction
ValidationResult    # Résultat pytest (ACCEPTED / REJECTED / REGRESSION)
```

---

## 4. Structure Backend / Frontend

```
backend/
├── core/           # Contrats Pydantic & configuration globale
├── analyzer/       # Repository Analyzer + Detection Agent  (Azza)
├── rag/            # RAG Statique + RAG Dynamique ChromaDB  (Azza)
├── repair/         # Repair Agent + génération de patches   (Khalil)
├── validation/     # Sandbox Docker + Pytest + Régression   (Khalil)
├── llm/            # Model Router (Ollama local / OpenRouter cloud)
├── orchestrator/   # Pipeline multi-agents + boucle correction
├── api/            # Backend REST FastAPI
└── tests/          # Tests unitaires du système

frontend/
├── src/
│   ├── pages/
│   │   ├── Home.jsx        # Formulaire URL GitHub
│   │   └── Job.jsx         # Suivi en direct (SSE) + tableau de bord des défauts
│   └── components/         # Dashboard, DefectCard, DiffView, ExportBar, ProgressTracker
└── public/
```

---

## 5. IA Frugale — Model Router

| Tâche | Complexité | Modèle utilisé |
|-------|-----------|----------------|
| Analyse statique (Ruff) | Nulle | Déterministe (0 token) |
| Embeddings RAG | Faible | Ollama local (`nomic-embed-text`) |
| Classification bug | Faible | Ollama local (`qwen2.5-coder:7b`) |
| Génération de patch | Élevée | OpenRouter cloud (`claude-3.5-sonnet`) |

---

## 6. Règles d'ingénierie

1. **Aucun code LLM n'est accepté sans validation Pytest**
2. **Aucun dossier vide** dans le dépôt Git
3. **Commits** au format : `T0.3: definir schemas pydantic`
4. **Toujours travailler** sur `develop`, merger sur `main` quand c'est terminé
5. **Sandbox Docker** avec timeout 30s maximum pour Pytest
