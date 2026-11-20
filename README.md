# 🤖 Multiagent Code Repair System

**Système intelligent multi-agent de détection, d'analyse, de correction et de validation des défauts logiciels**

| | |
|---|---|
| **Auteurs** | Azza Jaziri & Khalil Ben Abada |
| **Année** | 2026 – 2027 |
| **Langage** | Python 3.11+ / React |
| **Statut** | 🚧 En développement |

---

## 🎯 Description

Ce système automatise le cycle complet de correction des bugs dans un dépôt GitHub Python :

```
URL GitHub ──► Détection ──► Analyse ──► Correction ──► Validation ──► Rapport
```

1. **Cloner et analyser** un dépôt GitHub Python
2. **Détecter les bugs** avec des analyseurs statiques (Ruff, Flake8) + LLM
3. **Analyser la cause racine** de chaque anomalie (RCA)
4. **Générer un patch minimal** au format Search/Replace
5. **Valider la correction** par tests unitaires en sandbox Docker isolée
6. **Apprendre** des corrections passées via un RAG dynamique (ChromaDB)

---

## 🚀 Guide de Démarrage Rapide

### 1. Démarrer le Backend (FastAPI)

Ouvrez un terminal PowerShell :

```powershell
# 1. Se placer dans le dossier backend
cd "c:\Users\MSI\Desktop\projet kahayti\multiagent-code-repair\backend"

# 2. Activer l'environnement virtuel (s'il n'est pas déjà actif)
venv\Scripts\activate

# 3. Lancer le serveur FastAPI avec rechargement automatique
uvicorn main:app --reload --port 8000
```

Accès aux services Backend :
* 🌐 **API Home :** [http://localhost:8000](http://localhost:8000)
* 📑 **Documentation Swagger :** [http://localhost:8000/docs](http://localhost:8000/docs)
* 🩺 **Health Check :** [http://localhost:8000/health](http://localhost:8000/health)

---

### 2. Démarrer le Frontend (React + Vite)

Ouvrez un **deuxième** terminal PowerShell :

```powershell
# 1. Se placer dans le dossier frontend
cd "c:\Users\MSI\Desktop\projet kahayti\multiagent-code-repair\frontend"

# 2. Lancer le serveur de développement React
npm run dev
```

Accès à l'application Web :
* 🖥️ **Interface Web :** [http://localhost:5173](http://localhost:5173)

---

## 🏗️ Architecture du Projet

```
multiagent-code-repair/
├── backend/
│   ├── main.py         ► Point d'entrée FastAPI
│   ├── core/           ► Contrats Pydantic (schemas.py) & Config (config.py)
│   ├── analyzer/       ► Analyse du dépôt + Détection (Azza)
│   ├── rag/            ► RAG Statique + Dynamique ChromaDB (Azza)
│   ├── repair/         ► Génération de patches + Test repro (Khalil)
│   ├── validation/     ► Sandbox Docker + Pytest (Khalil)
│   ├── llm/            ► Model Router (Ollama / OpenRouter)
│   ├── orchestrator/   ► Pipeline multi-agents
│   ├── api/            ► Routes REST FastAPI
│   └── tests/          ► Tests unitaires du système
│
├── frontend/
│   ├── src/
│   │   ├── pages/      ► Home.jsx, Dashboard.jsx
│   │   └── components/ ► Composants UI
│   └── package.json
│
├── ARCHITECTURE.md     ► Spécification détaillée des flux
├── CONTRIBUTING.md     ► Conventions Git et commits
└── README.md
```

---

## 🛠️ Stack Technique

| Rôle | Technologie |
|---|---|
| Contrats de données | Pydantic v2 |
| Analyse statique | Ruff, Flake8, Mypy |
| Base vectorielle | ChromaDB |
| LLM local | Ollama (`qwen2.5-coder:7b`) |
| LLM cloud | OpenRouter (`claude-3.5-sonnet`) |
| Sandbox & Tests | Pytest + Docker |
| Backend API | FastAPI + Uvicorn |
| Frontend | React + Vite + Tailwind CSS |

---

## 🌿 Branches Git & Conventions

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

## 👥 Auteurs

* **Azza Jaziri** — Repository Analyzer, RAG Statique & Dynamique, Detection Agent
* **Khalil Ben Abada** — Repair Agent, Validation Agent, Orchestrateur, API
