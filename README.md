# Multiagent Code Repair System

**Système intelligent multi-agent de détection, d'analyse, de correction et de validation des défauts logiciels**

| | |
|---|---|
| **Auteurs** | Azza Jaziri & Khalil Ben Abada |
| **Année** | 2026 – 2027 |
| **Langage** | Python 3.11+ |
| **Statut** | En développement |

---

## Description

Ce système automatise le cycle complet de correction des bugs dans un dépôt GitHub Python :

```
URL GitHub ──► Détection ──► Analyse ──► Correction ──► Validation ──► Rapport
```

1. **Cloner et analyser** un dépôt GitHub Python
2. **Détecter les bugs** avec des analyseurs statiques (Ruff, Flake8) + LLM
3. **Analyser la cause racine** de chaque anomalie
4. **Générer un patch minimal** au format Search/Replace (sans casser le code)
5. **Valider la correction** par tests unitaires en sandbox Docker isolée
6. **Apprendre** des corrections passées via un RAG dynamique (ChromaDB)

---

##  Architecture

```
backend/
├── core/           ► Contrats Pydantic partagés entre tous les agents
├── analyzer/       ► Analyse du dépôt + Détection (Azza)
├── rag/            ► RAG Statique + RAG Dynamique ChromaDB (Azza)
├── repair/         ► Génération de patches + Test de reproduction (Khalil)
├── validation/     ► Sandbox Docker + Pytest + Détection de régression (Khalil)
├── llm/            ► Model Router IA Frugale (Ollama local / OpenRouter cloud)
├── orchestrator/   ► Pipeline multi-agents + Boucle de correction
├── api/            ► Backend REST FastAPI
└── tests/          ► Tests unitaires du système

frontend/
└── src/
    ├── pages/      ► Home (URL GitHub) + Dashboard (Suivi + Diff)
    └── components/ ► Composants réutilisables React
```

---

##  Stack Technique

| Rôle | Technologie |
|------|-------------|
| Contrats de données | Pydantic v2 |
| Analyse statique | Ruff, Flake8, Mypy |
| Base vectorielle | ChromaDB |
| LLM local | Ollama (`qwen2.5-coder:7b`) |
| LLM cloud | OpenRouter (`claude-3.5-sonnet`) |
| Sandbox & Tests | Pytest + Docker |
| Backend API | FastAPI + Uvicorn |
| Frontend | React + Tailwind CSS |

---

##  Installation

### Prérequis
- Python 3.11+
- Git
- Docker Desktop
- Ollama

### Lancer le backend

```bash
# 1. Cloner le projet
git clone https://github.com/Khalilabada/multiagent-code-repair.git
cd multiagent-code-repair

# 2. Créer un environnement virtuel
cd backend
python -m venv venv
venv\Scripts\activate      # Windows
source venv/bin/activate   # Linux / Mac

# 3. Installer les dépendances
pip install -r requirements.txt

# 4. Configurer les variables d environnement
cp .env.example .env
# Editez .env et ajoutez votre clé OpenRouter
```

---

##  Branches Git

| Branche | Usage |
|---------|-------|
| `main` | Code stable validé uniquement |
| `develop` | Développement quotidien |

### Convention des commits

```
T0.3: definir schemas pydantic
A1.2: implementer pre-flight check
K2.2: generer patch search replace
```

---

##  Feuille de route

- [x] **T0.1** — Initialiser le dépôt Git et la structure du projet
- [x] **T0.2** — Définir l'architecture globale
- [ ] **T0.3** — Définir les contrats de données Pydantic
- [ ] **T0.4** — Définir les conventions Git
- [ ] **A1.x** — Repository Analyzer & Pre-flight Check
- [ ] **K2.x** — Repair Agent & Génération de patches
- [ ] **F1.x** — Benchmark & Évaluation finale

---

##  Auteurs

| Nom | Rôle |
|-----|------|
| **Azza Jaziri** | Repository Analyzer, RAG Statique & Dynamique, Detection Agent |
| **Khalil Ben Abada** | Repair Agent, Validation Agent, Orchestrateur, API |
