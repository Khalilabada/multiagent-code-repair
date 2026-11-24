# 🤖 Multiagent Code Repair System

**Système intelligent multi-agent de détection, d'analyse, de correction et de validation des défauts logiciels**

| | |
|---|---|
| **Auteurs** | Azza Jaziri & Khalil Ben Abada |
| **Année** | 2026 – 2027 |
| **Langages Supportés** | Python, JavaScript/TypeScript, Java, Go |
| **Stack Principale** | FastAPI, React, Docker Sandboxes, ChromaDB, LangGraph |
| **Statut** | 🚀 US01 Complète — US02 en cours |

---

## 🎯 Description du Projet

Ce système automatise le cycle complet de correction des bugs logiciels sur n'importe quel dépôt GitHub compatible :

```
URL GitHub ──► Ingestion & Profilage ──► Détection ──► Analyse ──► Correction ──► Validation Docker ──► RAG Dynamique
```

1. **Ingestion & Profilage Universel (US01) :** Clone isolé, détection automatique du langage (Python, JS/TS, Java, Go), analyse des dépendances et de la suite de tests (ou bascule automatique en mode Audit).
2. **Détection Multi-Langages (US02) :** Analyseurs statiques (Ruff, ESLint, Checkstyle, Golangci-lint) + détection par LLM.
3. **Analyse de Cause Racine (US03) :** RCA catégorisée et priorisée selon la sévérité.
4. **Génération de Patchs (US04) :** Patch Search/Replace minimal + test unitaire de reproduction (TDD).
5. **Validation en Sandbox Docker (US05) :** Exécution hermétique et sécurisée dans des conteneurs dédiés.
6. **Mémoire & Apprentissage (US06) :** Enregistrement des solutions validées dans ChromaDB (RAG dynamique).

---

## 🏗️ Structure du Projet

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
│   ├── core/                         ► Contrats Pydantic (schemas.py) & Config
│   ├── analyzer/                     ► Ingestion, Preflight & Profilers (US01)
│   │   ├── repo_loader.py            ► [A1.1] Clonage isolé Git
│   │   ├── preflight_checker.py      ► [A1.2] Détection langage & Sandbox
│   │   ├── project_profiler.py       ► [A1.3] Profilage des sources & dépendances
│   │   └── test_profiler.py          ► [A1.4] Analyse des tests & mode Audit
│   ├── rag/                          ► RAG Statique & Dynamique ChromaDB
│   ├── repair/                       ► Génération de patchs & tests repro
│   ├── validation/                   ► Validation Docker & Sandbox Runner
│   ├── llm/                          ► Router LLM (Ollama / OpenRouter)
│   ├── orchestrator/                 ► Orchestration LangGraph
│   ├── api/                          ► Routes de l'API REST
│   └── tests/                        ► Suites de tests du système
│       └── test_us01_pipeline.py     ► Pipeline d'intégration US01
│
├── frontend/                         ► Interface Utilisateur React + Vite + Tailwind
│   ├── src/
│   └── package.json
│
├── ARCHITECTURE.md                   ► Architecture détaillée et contrats
├── CONTRIBUTING.md                   ► Guide de contribution et Git Flow
└── README.md                         ► Ce document
```

---

## 🚀 Guide de Démarrage Rapide

### 1. Démarrer le Backend (FastAPI)

```powershell
# 1. Se placer dans le dossier backend
cd backend

# 2. Activer l'environnement virtuel
.\venv\Scripts\activate

# 3. Lancer l'API FastAPI
uvicorn main:app --reload --port 8000
```

* 🌐 **API Home :** [http://localhost:8000](http://localhost:8000)
* 📑 **Swagger API Docs :** [http://localhost:8000/docs](http://localhost:8000/docs)
* 🩺 **Health Check :** [http://localhost:8000/health](http://localhost:8000/health)

---

### 2. Démarrer le Frontend (React + Vite)

```powershell
# 1. Se placer dans le dossier frontend
cd frontend

# 2. Lancer le serveur de développement
npm run dev
```

* 🖥️ **Interface Web :** [http://localhost:5173](http://localhost:5173)

---

### 3. Tester le Pipeline US01 (Analyse de Dépôt)

Vous pouvez tester l'ingestion et l'analyse de n'importe quel dépôt GitHub en une seule commande :

```powershell
cd backend
.\venv\Scripts\activate
python tests/test_us01_pipeline.py
```

> 💡 Modifiez la variable `REPO_URL` dans `backend/tests/test_us01_pipeline.py` pour tester le dépôt de votre choix (Python, JS, Java, Go).

---

## 🛠️ Stack Technique

| Rôle | Technologie |
|---|---|
| **Contrats inter-agents** | Pydantic v2 |
| **Ingestion & Profilage** | Git CLI, Libs standard, Regex multi-langages |
| **Environnements Sandbox** | Docker (`sandbox-python`, `sandbox-node`, `sandbox-java`, `sandbox-go`) |
| **Linters & Qualité** | Ruff, ESLint, Checkstyle, Golangci-lint |
| **Base Vectorielle (RAG)** | ChromaDB |
| **Orchestration Multi-Agents**| LangGraph |
| **LLMs Supportés** | Ollama (`qwen2.5-coder`), OpenRouter (`claude-3.5-sonnet`) |
| **Backend API** | FastAPI + Uvicorn |
| **Frontend UI** | React 18 + Vite + Tailwind CSS v3 |

---

## 👥 Équipe Projet

* **Azza Jaziri** — Ingestion & Profilage, RAG Statique & Dynamique, Agent de Détection
* **Khalil Ben Abada** — Agent de Réparation, Agent de Validation (Docker), Orchestration, API & Frontend
