# Guide de Contribution — Multiagent Code Repair System

**Auteurs :** Azza Jaziri & Khalil Ben Abada  
**Version :** 1.0

---

## 1. Branches Git

| Branche | Usage | Règle |
|---------|-------|-------|
| `main` | Code stable validé | Jamais de travail direct ici |
| `develop` | Développement quotidien | Tout le travail ici |

### Schéma des branches

```
main       <- Code stable uniquement (merge depuis develop)
  |
develop    <- Tout le travail quotidien d'Azza et Khalil
```

---

## 2. Convention des Commits

### Format obligatoire

```
ID_TACHE: description courte en minuscules
```

### Exemples corrects

```
T0.3: definir les contrats de donnees pydantic
T0.4: definir les conventions git
A1.1: implementer le module import github
A1.2: implementer le pre-flight check
A2.3: indexer les fiches dans chromadb
A3.2: integrer ruff et flake8
K1.2: analyser la cause racine du defaut
K2.2: generer patch search replace
K2.2bis: generer le test de reproduction
K3.2: implementer sandbox pytest avec timeout
K4.2: developper le moteur d orchestration
T2.1: developper le model router frugal
T3.1: configurer le backend fastapi
F1.2: constituer le golden dataset reference
```

---

## 3. Tableau des prefixes de taches

| Prefixe | Responsable | Domaine |
|---------|-------------|---------|
| `T0.x` | Commun | Fondations du projet |
| `T0.5` | Commun | MVP Tranche Verticale |
| `A1.x` | Azza | Repository Analyzer & Pre-flight Check |
| `A2.x` | Azza | RAG Statique — Fiches ChromaDB |
| `A3.x` | Azza | Detection Agent (Linters + LLM) |
| `A4.x` | Azza | RAG Dynamique — Memoire d experiences |
| `A5.x` | Azza | Client LLM Local (Ollama) |
| `K1.x` | Khalil | Analysis Agent — Cause Racine |
| `K2.x` | Khalil | Repair Agent — Generation de Patches |
| `K3.x` | Khalil | Validation Agent — Sandbox & Tests |
| `K4.x` | Khalil | Orchestrateur Multi-Agents |
| `K5.x` | Khalil | Client LLM Cloud (OpenRouter) |
| `T1.x` | Commun | Framework de Skills |
| `T2.x` | Commun | Model Router IA Frugale |
| `T3.x` | Commun | Backend FastAPI & Frontend React |
| `F1.x` | Commun | Benchmark & Evaluation Finale |

---

## 4. Workflow quotidien complet

```powershell
# ETAPE 1 — Toujours partir de develop a jour
git checkout develop
git pull origin develop

# ETAPE 2 — Faire votre travail et commiter
git add .
git commit -m "A1.2: implementer le pre-flight check"

# ETAPE 3 — Pousser sur develop
git push origin develop

# ETAPE 4 — Merger sur main UNIQUEMENT quand la tache est 100% terminee
git checkout main
git merge develop
git push origin main
git checkout develop
```

---

## 5. Regles obligatoires

### A toujours faire
1. Travailler sur la branche `develop`
2. Verifier `git status` avant chaque commit
3. Tester le code avant de pusher
4. Respecter le format des commits (ID: description)
5. Merger sur `main` uniquement quand la tache est validee

### A ne jamais faire
1. Commiter directement sur `main`
2. Commiter le fichier `.env` (il contient vos cles secretes)
3. Commiter le dossier `venv/` (environnement virtuel)
4. Commiter le dossier `.chroma/` (base de donnees locale)
5. Commiter le dossier `workspace_temp/` (dossiers temporaires)
6. Pousser du code non teste sur `main`

---

## 6. Structure des dossiers et responsabilites

| Dossier | Responsable | Description |
|---------|-------------|-------------|
| `backend/core/` | Commun | Schemas Pydantic & Configuration |
| `backend/analyzer/` | Azza | Analyse du depot et detection |
| `backend/rag/` | Azza | RAG Statique et Dynamique |
| `backend/repair/` | Khalil | Generation de patches |
| `backend/validation/` | Khalil | Sandbox Docker et tests |
| `backend/llm/` | Commun | Model Router et clients LLM |
| `backend/orchestrator/` | Khalil | Pipeline multi-agents |
| `backend/api/` | Commun | Backend REST FastAPI |
| `backend/tests/` | Commun | Tests unitaires du systeme |
| `frontend/` | Commun | Interface React |

---

## 7. Contrats de donnees entre Azza et Khalil

Azza et Khalil communiquent uniquement via les schemas Pydantic
definis dans `backend/core/schemas.py`.

```
Azza produit       ->   Khalil consomme
ProjectProfile     ->   Detection Agent
DefectCandidate    ->   Analysis Agent
RepairExperience   ->   RAG Dynamique

Khalil produit     ->   Azza consomme
ValidationResult   ->   RAG Dynamique (indexation)
```

---

## 8. Checklist avant chaque merge sur main

Avant de merger `develop` sur `main`, verifiez :

- [ ] Le code s execute sans erreur
- [ ] Les tests unitaires passent (pytest backend/tests/)
- [ ] Le format du commit est correct (ID: description)
- [ ] Aucun fichier .env ou venv/ n est inclus
- [ ] La tache est marquee Terminee dans le fichier Excel de suivi
