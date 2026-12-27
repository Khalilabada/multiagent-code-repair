# Multiagent Code Repair System

**Système intelligent multi-agent de détection, d'analyse, de correction et de validation des défauts logiciels**

| | |
|---|---|
| **Auteurs** | Azza Jaziri & Khalil Ben Abada |
| **Année** | 2026 – 2027 |
| **Langages Supportés** | Python (V1, CdC §4.1) ; JavaScript/TypeScript, Java et Go détectés mais refusés au préflight (prévus en V2) |
| **Stack Principale** | FastAPI, React + Vite + Tailwind, Docker Sandboxes, ChromaDB, orchestrateur Python maison |
| **Statut** | Prototype fonctionnel de bout en bout. Solide sur la preuve des corrections, encore faible sur la détection de vrais bugs (voir « Évaluation scientifique ») |

---

## Description du Projet

Ce système automatise le cycle complet de correction des bugs logiciels sur n'importe quel dépôt GitHub compatible :

```
URL GitHub ──► Ingestion & Profilage ──► RAG Statique ──► Détection ──► Analyse ──► Correction ──► Validation Docker ──► RAG Dynamique
```

1. **Ingestion & Profilage Universel (US01) :** Clonage isolé, détection automatique du langage (Python, JS/TS, Java, Go), analyse des dépendances et de la suite de tests (avec bascule automatique en mode Audit si 0 test).
2. **Base de Connaissances & RAG Statique (US02) :** Base vectorielle ChromaDB contenant les patrons de défauts internationaux (CWE, PEP, ESLint, SpotBugs, Effective Go), indexée et interrogeable sémantiquement par les agents.
3. **Détection (US03) :** Analyse statique Python (Ruff, mypy, Semgrep) + détection par LLM fonction par fonction, puis tri « vrai bug ou bruit ? ».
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
│   ├── orchestrator/                 ► Orchestrateur Python maison (machine à états, workflow.py)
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
uvicorn main:app --port 8000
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
| GET | `/memory`, `/memory/search?q=` | Contenu du RAG et essai de la recherche |
| GET | `/benchmarks` | Mesures enregistrées (CdC §15) |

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

Le front appelle `/api/*`, que Vite redirige vers FastAPI.

| Page | Contenu |
|---|---|
| `/` | Accueil : sculpture 3D du dépôt (three.js) pilotée par le défilement |
| `/tableau-de-bord` | Bilan de toutes les analyses, analyses en cours |
| `/analyser` | Lancement d'une analyse |
| `/jobs/:id` | Suivi en direct, puis défauts, diffs, tests, décisions et export (JSON, Markdown, PDF) |
| `/history` | Historique |
| `/memoire` | RAG : fiches, corrections prouvées, corrections refusées, essai de la recherche |
| `/evaluation` | Mesures du benchmark |
| `/ci` | Workflow GitHub Actions |

**Évaluer :** `python -m benchmark.run_benchmark --rag none|static|full` (ajouter `--real` pour les vrais bugs). La mémoire
dynamique du benchmark est vide au départ et séparée de celle de l'application.

Vérification : `npm run lint` puis `npm run build`.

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
| **Orchestration Multi-Agents**| Orchestrateur Python maison (`orchestrator/workflow.py`) |
| **LLMs Supportés** | Ollama (`qwen2.5-coder:7b`), et toute API compatible OpenAI : Gemini, Groq, OpenRouter, Mistral, NVIDIA (réglages dans `backend/.env.example`) |
| **Backend API** | FastAPI + Uvicorn |
| **Frontend UI** | React 19 + Vite + Tailwind CSS v3 |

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


---

## Lancer et tester l'application

### 1. Installation (une seule fois)

```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env        # puis renseigner au moins une clé LLM (GEMINI_API_KEY, GROQ_API_KEY...) ou lancer Ollama
cd ..\frontend
npm install
```

Validation Docker (Python uniquement) : construire l'image sandbox depuis la racine du projet :

```powershell
docker build -f docker/sandboxes/Dockerfile.python --build-arg PYTHON_VERSION=3.11 -t sandbox-python:3.11 -t sandbox-python:latest docker/sandboxes
```

### 2. Démarrer

```powershell
# terminal 1 : API (http://127.0.0.1:8000, doc interactive sur /docs)
cd backend ; .\venv\Scripts\Activate.ps1 ; uvicorn main:app --port 8000

# terminal 2 : interface (http://localhost:5173)
cd frontend ; npm run dev
```

Puis coller l'URL d'un dépôt GitHub public dans l'interface. Sans interface :

```powershell
curl.exe -X POST http://127.0.0.1:8000/analyze -H "Content-Type: application/json" -d "{\"repo_url\": \"https://github.com/<owner>/<repo>\", \"max_defects\": 3}"
curl.exe http://127.0.0.1:8000/status/<job_id>
curl.exe http://127.0.0.1:8000/results/<job_id>/report.md
```

L'orchestrateur s'utilise aussi en ligne de commande (sans Docker avec `--no-validate`, un LLM reste nécessaire) : `cd backend ; python -m orchestrator --url <URL> --max-defects 3 --no-validate --report rapport.md`.

### 3. Tests

```powershell
cd backend
pytest                                   # tests hermétiques (sans LLM ni réseau) : US05 à US32
pytest --ignore=tests/test_us06_pipeline.py   # idem sans Docker
$env:RUN_LIVE_TESTS=1 ; pytest           # ajoute les scénarios live US01-US04 + E2E (vrais LLM, réseau)
cd ..\frontend ; npm run build          # vérifie que le frontend compile
```

### Départ par symptôme (recommandé quand on connaît le problème)

Au lieu de lire tout le dépôt, le système part de ce que vous observez : le code d'un test qui échoue, le chemin d'un test du
dépôt, ou un message d'erreur. Champ « Symptôme » de l'interface, `"symptom"` dans `POST /analyze`, ou en ligne de commande :

```powershell
python -m orchestrator --url <URL> --symptom test_qui_echoue.py
```

Le test est exécuté dans la sandbox en notant les fonctions qu'il traverse ; l'IA cherche la cause dans celles-ci seulement. Le test
fourni n'est jamais réécrit et sert de preuve, avec les tests du dépôt. Avec un message d'erreur seul, l'IA doit écrire le test.
Mesure : `python -m benchmark.run_benchmark --real --symptom` (réparation d'un bug signalé, pas détection).

### Moderniser le code (sans IA)

Choix « Moderniser le code » de la page Analyse, `"modernize": true` dans `POST /analyze`, ou :

```powershell
python -m orchestrator --url <URL> --modernize
```

Les corrections sûres de Ruff (syntaxe ancienne) sont appliquées sur une copie, pour la plus ancienne version de
Python que le dépôt accepte (dépôt compatible Python 2 : refusé). Les tests du dépôt sont ensuite relancés ; si l'un d'eux casse, le
fichier fautif est cherché et écarté. Chaque fichier devient une carte « À revoir » : vous acceptez, puis Pull Request.
Ce ne sont **pas** des bugs corrigés, et un code que les tests n'exécutent pas n'est pas vérifié. Sans tests : « NON testé ».

### Plan d'action

Chaque résultat commence par un plan classé : corrections prouvées à accepter, tests déjà en échec, propositions à vérifier,
défauts sans correction, puis tests à ajouter ou modernisation. Il est calculé par des règles fixes à partir du rapport
(`backend/orchestrator/plan.py`), sans appel IA. Il figure aussi dans `report.md`.

### Utiliser les skills depuis un agent (MCP)

Les 7 skills de `backend/skills/` (préflight, analyse statique, recherche RAG, cause racine, patch isolé, tests en sandbox,
preuve complète d'une correction)
sont exposées comme outils MCP. Ouvrir un client MCP à la racine du projet : il lit `.mcp.json` et demande d'autoriser
`code-repair-skills`. Le pipeline web appelle les mêmes composants directement, sans passer par les skills.

**Sans quota d'API** : l'agent (ex. Claude Code) lit le code et écrit le test et le patch ; `prove_fix` répond « prouvé » ou
« refusé » avec les règles du pipeline, sans aucun appel LLM. Seul `root_cause_analysis` consomme le quota de `backend/.env`.
Dans Claude Code : `/chercher-bugs C:/projets/mon_depot paquet/module.py lignes 1 à 150`.
Mesure du 23/12/2026 : 5 vrais bugs qui n'ont pas servi à écrire la consigne, un seul essai, réponses cachées, morceau de code fautif
indiqué. Bugs attendus prouvés et confirmés par le test des auteurs : Opus 2 sur 5, Sonnet 0 sur 5 (d'où `model: opus` dans la commande) ;
un 3e bug est trouvé mais un ancien test du dépôt exige le comportement bogué (réponse « CONFLIT »). Échantillon petit : une tendance.
« Prouvé » veut dire rouge puis vert : un humain vérifie la valeur attendue.

### Bibliothèques vulnérables et dépôts mélangés

- Les versions fixées (`nom==1.2.3`) des fichiers `requirements*.txt` sont comparées à la base publique OSV, sans IA. La version
  corrigée est installée dans la sandbox et la suite de tests est relancée. Seuls le nom et la version de chaque bibliothèque
  sont envoyés à osv.dev ; `DEPS_AUDIT=false` désactive ce contrôle.
- Un dépôt mélangé (ex. `backend/` Python + `frontend/` JavaScript) est accepté : seule la partie Python est analysée, et le
  rapport dit ce qui ne l'a pas été.

### Limites connues

- La **preuve par tests** (sandbox Docker + pytest) n'existe que pour **Python** ; un dépôt sans aucun fichier Python est refusé dès le départ.
- Les résultats sont conservés sur disque (`JOBS_DIR`), mais une analyse en cours est interrompue par un redémarrage de l'API ; une seule analyse à la fois par défaut (`API_MAX_CONCURRENT_JOBS`).
- Définir `API_KEY` dans `backend/.env` pour exiger l'en-tête `X-API-Key` sur toute l'API, sauf `/` et `/health`. Mettre la même valeur dans `frontend/.env.local` : le proxy de Vite l'ajoute à chaque appel, flux SSE compris.

## Évaluation scientifique (benchmark)

Le dossier `backend/benchmark/` contient 7 petits dépôts Python avec un **bug réaliste connu**, des tests
existants qui passent, un **test « oracle » caché** (rouge avant correction, vert après) et un correctif de
référence. L'oracle vérifie objectivement ce que le système affirme : une « correction prouvée » dont l'oracle
échoue est une **fausse preuve**.

```powershell
cd backend
python -m benchmark.run_benchmark                    # tous les cas (LLM + Docker requis)
python -m benchmark.run_benchmark --cases c01 c03    # une sélection
python -m benchmark.run_benchmark --no-tdd           # ablation : sans « test d'abord »
python -m benchmark.run_benchmark --real             # vrais bugs tirés de dépôts publics (cases_real/)
python -m benchmark.run_benchmark --single-agent     # référence : un seul appel IA, sans agents ni preuve
pytest tests/test_us14_benchmark.py -q               # valide les cas eux-mêmes (sans LLM ni Docker)
```

Métriques (CdC §15) : rappel de détection, taux de corrections prouvées, fausses preuves, précision des
preuves, corrections justes non prouvées, durée. Rapports dans `backend/benchmark/results/`.

**« Test d'abord » (TDD agentique).** Avant de générer le patch, le système écrit le test de reproduction,
le vérifie ROUGE sur le code d'origine (Docker), puis impose ce test au patch. Désactivable : `TDD_FIRST=false`.

**Test forcé.** Si ce test modifie lui-même un attribut d'un objet ou appelle une fonction interne (`_nom`), l'IA doit d'abord
en écrire un qui passe par les fonctions publiques. Sinon la correction est classée « À revoir : protection », jamais « prouvée »,
et n'entre pas dans la mémoire RAG. Limite : un vrai bug visible seulement par une fonction interne est aussi classé « à revoir ».

**Garde-fous anti-hallucination** (`repair/patch_guards.py`) : import manquant ajouté ou patch refusé,
diagnostic Ruff encore présent après le patch, test qui lit le texte du code source.

## Lancement en une commande, rapidité et validation humaine

```powershell
.\start.ps1                 # diagnostic + API (8000) + interface (5173)
cd backend; .\venv\Scripts\python doctor.py   # diagnostic seul : clés, Docker, image sandbox, ports
```

- **Human-in-the-loop à deux endroits.**
  1. *Avant la réparation* : après la détection, l'analyse se met en pause (statut `awaiting_review`). Vous cochez les
     défauts à réparer et pouvez ajouter une indication (« regarde la branche adulte »), qui est transmise aux agents
     d'analyse et de réparation. Sans réponse sous `REVIEW_TIMEOUT` (900 s), la présélection automatique s'applique.
     API : `POST /analyze {"review_defects": true}`, `GET /jobs/{id}/candidates`, `POST /jobs/{id}/selection`.
  2. *Après la réparation* : vous acceptez ou refusez chaque correctif ; seuls les correctifs acceptés vont dans le
     `.diff` ou la Pull Request. La fusion reste toujours humaine.
- **Plus rapide** : la baseline Docker (dépendances + suite de tests d'origine) tourne en parallèle de la détection LLM.
  Le temps d'attente de la baseline et le temps de réflexion humain ne consomment pas le budget `PIPELINE_TIMEOUT`.
  Mesure sur le cas `c01_moyenne` du benchmark : 81 s au lieu de ~104 s, preuve L3 identique (un seul essai, à confirmer).
- **Résultats conservés** : chaque analyse terminée et vos décisions sont écrites dans `backend/jobs_data/` et
  rechargées au redémarrage de l'API (`JOBS_DIR=""` pour désactiver).
