# Multiagent Code Repair System

**Système intelligent multi-agent de détection, d'analyse, de correction et de validation des défauts logiciels**

| | |
|---|---|
| **Auteurs** | Azza Jaziri & Khalil Ben Abada |
| **Année** | 2026 – 2027 |
| **Langages Supportés** | Python, JavaScript/TypeScript, Java, Go |
| **Stack Principale** | FastAPI, React, Docker Sandboxes, ChromaDB, LangGraph |
| **Statut** | US01 à US07 implémentées \| US08 (orchestration) à venir |

---

## Description du Projet

Ce système automatise le cycle complet de correction des bugs logiciels sur n'importe quel dépôt GitHub compatible :

```
URL GitHub ──► Ingestion & Profilage ──► RAG Statique ──► Détection ──► Analyse ──► Correction ──► Validation Docker ──► RAG Dynamique
```

1. **Ingestion & Profilage Universel (US01) :** Clonage isolé, détection automatique du langage (Python, JS/TS, Java, Go), analyse des dépendances et de la suite de tests (avec bascule automatique en mode Audit si 0 test).
2. **Base de Connaissances & RAG Statique (US02) :** Base vectorielle ChromaDB contenant les patrons de défauts internationaux (CWE, PEP, ESLint, SpotBugs, Effective Go), indexée et interrogeable sémantiquement par les agents.
3. **Détection Multi-Langages (US03) :** Analyseurs statiques (Ruff, ESLint, Checkstyle, Golangci-lint) + détection par LLM.
4. **Analyse de Cause Racine (US04) :** RCA catégorisée et priorisée selon la sévérité.
5. **Génération de Patchs (US05) :** Patch Search/Replace minimal + test unitaire de reproduction (TDD).
6. **Validation en Sandbox Docker (US06) :** Exécution hermétique et sécurisée dans des conteneurs dédiés.
7. **Mémoire & Apprentissage (US07) :** Enregistrement des solutions validées dans ChromaDB (RAG dynamique).

---

## Structure du Projet

```
multiagent-code-repair/
├── docker/
│   └── sandboxes/                    ► Sandboxes isolées par langage
│       ├── Dockerfile.python         ► Sandbox Python 3.11 (pytest, ruff)
│       ├── Dockerfile.node           ► Sandbox Node 20 (jest, eslint)
│       ├── Dockerfile.java           ► Sandbox Java 17 / Maven (checkstyle)
│       └── Dockerfile.go             ► Sandbox Go 1.22 (golangci-lint)
│
├── backend/
│   ├── main.py                       ► Point d'entrée FastAPI
│   ├── core/                         ► Contrats Pydantic (schemas.py) & Config (config.py)
│   ├── analyzer/                     ► Ingestion, Preflight & Profilers (US01)
│   │   ├── repo_loader.py            ► [A1.1] Clonage isolé Git
│   │   ├── preflight_checker.py      ► [A1.2] Détection langage & Sandbox Docker
│   │   ├── project_profiler.py       ► [A1.3] Profilage des sources & dépendances
│   │   ├── test_profiler.py          ► [A1.4] Analyse des tests & mode Audit
│   │   ├── static_analyzer.py        ► [A3.2] Analyse statique Ruff/ESLint (DefectCandidate)
│   │   ├── llm_detector.py           ► [A3.3] Détection sémantique LLM + failover Ollama
│   │   └── defect_filter.py          ► [A3.4] Filtrage, déduplication & scoring
│   ├── rag/                          ► Base de Connaissances & RAG Statique (US02)
│   │   ├── knowledge_base/           ► Corpus modulaire JSON (Python, JS, Java, Go, CWE)
│   │   ├── corpus_loader.py          ► [A2.2] Chargement & validation modulaire
│   │   ├── indexer.py                ► [A2.3] Indexation vectorielle dans ChromaDB
│   │   └── retriever.py              ► [A2.4] Recherche sémantique multi-langages
│   ├── repair/                       ► Génération de patchs & tests de repro
│   ├── validation/                   ► Validation Docker & Sandbox Runner
│   ├── llm/                          ► Router LLM (Ollama / OpenRouter)
│   ├── orchestrator/                 ► Orchestration LangGraph
│   ├── api/                          ► Routes de l'API REST
│   └── tests/                        ► Suites de tests d'intégration du système
│       ├── test_us01_pipeline.py     ► Pipeline d'intégration US01 (Analyse & Profilage)
│       ├── test_us02_pipeline.py     ► Pipeline d'intégration US02 (RAG Statique)
│       └── test_us03_pipeline.py     ► Pipeline d'intégration US03 (Détection complète US01→US02→US03)
│
├── frontend/                         ► Interface Utilisateur React + Vite + Tailwind CSS
│   ├── src/
│   └── package.json
│
├── ARCHITECTURE.md                   ► Architecture détaillée et contrats
├── CONTRIBUTING.md                   ► Guide de contribution et Git Flow
└── README.md                         ► Ce document
```

---

## Guide de Démarrage Rapide

### 1. Configurer l'environnement (`.env`)

Avant de démarrer les services, initialisez votre fichier de variables d'environnement à partir du modèle :

```powershell
# 1. Se placer dans le dossier backend
cd backend

# 2. Créer le fichier .env local à partir du modèle
copy .env.example .env
```

> **Remarque importante :**
> - Le fichier `.env` est strictement **ignoré par Git** pour protéger vos clés secrètes.
> - Ouvrez `backend/.env` pour choisir votre fournisseur LLM : **Ollama** en local (gratuit par défaut) ou renseigner votre clé **OpenRouter** (`OPENROUTER_API_KEY`).

---

### 2. Démarrer le Backend (FastAPI)

```powershell
# 1. Se placer dans le dossier backend
cd backend

# 2. Activer l'environnement virtuel
.\venv\Scripts\activate

# 3. Lancer l'API FastAPI
uvicorn main:app --reload --port 8000
```

Accès aux services Backend :
* **API Home :** [http://localhost:8000](http://localhost:8000)
* **Swagger API Docs :** [http://localhost:8000/docs](http://localhost:8000/docs)
* **Health Check :** [http://localhost:8000/health](http://localhost:8000/health)

Endpoints principaux :

| Méthode | Route | Rôle |
|---|---|---|
| POST | `/analyze` | Lance une analyse (`repo_url` https GitHub/GitLab) et retourne un `job_id` |
| GET | `/status/{job_id}` | Étape courante et progression |
| GET | `/events/{job_id}` | Progression en direct (Server-Sent Events) |
| GET | `/results/{job_id}` | Rapport final structuré (défauts, patchs, validation) |
| GET | `/results/{job_id}/report.json` ou `report.md` | Rapport téléchargeable |

Une seule analyse tourne à la fois (`API_MAX_CONCURRENT_JOBS`) ; les suivantes sont mises en file d'attente. Si le port 8000
est déjà pris, lancer l'API sur un autre port et démarrer le front avec `VITE_API_TARGET=http://127.0.0.1:<port>`.

---

### 3. Démarrer le Frontend (React + Vite)

```powershell
# 1. Se placer dans le dossier frontend
cd frontend

# 2. Lancer le serveur de développement
npm run dev
```

Accès à l'application Web :
* **Interface Web :** [http://localhost:5173](http://localhost:5173)

Le front appelle `/api/*`, que Vite redirige vers FastAPI. Écrans : saisie de l'URL, suivi en direct des agents, tableau de
bord des défauts (diff coloré avant/après, logs de tests, décision de validation) et export du rapport (JSON, Markdown, PDF via
l'impression du navigateur). Vérification : `npm run lint` puis `npm run build`.

---

### 4. Exécuter les Pipelines de Tests des User Stories

#### Tester l'US01 (Ingestion & Profilage) :
```powershell
cd backend
python tests/test_us01_pipeline.py
```
> *(Clone, vérifie l'éligibilité, extrait les dépendances et profile la suite de tests du dépôt cible)*.

#### Tester l'US02 (RAG Statique & Recherche Vectorielle) :
```powershell
cd backend
python tests/test_us02_pipeline.py
```
> *(Valide les contrats Pydantic, charge le corpus modulaire, indexe dans ChromaDB et teste la recherche sémantique multi-langages)*.

#### Tester l'US03 — Pipeline complet US01→US02→US03 (Détection) :
```powershell
cd backend
python tests/test_us03_pipeline.py
```
> *(11 tests : PreflightChecker, ProjectProfiler, RAG, StaticAnalyzer Ruff, LLMDetector failover, DefectFilter + intégration bout-en-bout)*.

#### Tester l'US03 avec de vrais dépôts GitHub :
```powershell
cd backend
python tests/test_us03_pipeline.py --real-repos
```
> *(Clone et analyse 5 dépôts réels : flask-by-example, express, spring-petclinic, gin, votre repo restaurant)*.

---

## Stack Technique

| Rôle | Technologie |
|---|---|
| **Contrats inter-agents** | Pydantic v2 |
| **Ingestion & Profilage** | Git CLI, Inspection statique AST / Regex |
| **Base Vectorielle (RAG)** | ChromaDB (Collection `static_knowledge_base`) |
| **Environnements Sandbox** | Docker (`sandbox-python`, `sandbox-node`, `sandbox-java`, `sandbox-go`) |
| **Linters & Qualité** | Ruff, ESLint, Checkstyle, Golangci-lint |
| **Orchestration Multi-Agents**| LangGraph |
| **LLMs Supportés** | Ollama (`qwen2.5-coder`), OpenRouter (`claude-3.5-sonnet`) |
| **Backend API** | FastAPI + Uvicorn |
| **Frontend UI** | React 18 + Vite + Tailwind CSS v3 |

---

## Branches Git & Conventions

* `main` : Code stable validé uniquement
* `develop` : Développement quotidien

### Format des commits
```
ID_TACHE: description courte en minuscules
```
*Exemples :*
* `T0.3: definir les contrats de donnees pydantic`
* `T3.1: configurer le backend fastapi`
* `T3.2: initialiser l application react avec vite`

---

## Équipe Projet

* **Azza Jaziri** — Ingestion & Profilage (US01), RAG Statique & Dynamique (US02), Agent de Détection
* **Khalil Ben Abada** — Agent de Réparation, Agent de Validation (Docker), Orchestration, API & Frontend
