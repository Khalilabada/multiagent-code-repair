# Architecture Globale — Multiagent Code Repair System

**Auteurs :** Azza Jaziri & Khalil Ben Abada  
**Version :** 1.1 (décembre 2026)

---

## 1. Vue d'ensemble

Le système est composé de **5 agents spécialisés** coordonnés par un **Orchestrateur**.  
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
    ├── REJECTED ──► retour à [3] (nombre d'essais borné : `MAX_REPAIR_ITERATIONS`)
    │
    ├── AUDIT_ONLY ──► correctif proposé, NON prouvé : décision humaine
    │
    └── ACCEPTED ──► mémoire RAG dynamique ──► Rapport final
```

---

### Détection : du moins cher au plus cher

1. **Outils sans IA** : Ruff, mypy, Semgrep, et la base OSV pour les bibliothèques vulnérables à version exacte.
2. **Lecture par l'IA**, fonction par fonction, en commençant par le code risqué et modifié récemment (`git blame`).
3. **Relecture par des modèles plus forts**, tant que leur quota le permet. S'ils n'ont pas tout relu, le rapport annonce une « analyse partielle ».
4. **Recoupements sans IA** : une plainte contredite par le fichier entier (nom défini, propriété `@property`) devient du bruit.
5. **Tri par l'IA** : vrai bug, bruit ou doute. Le modèle fort juge en premier ; le « bruit » d'un modèle rapide ne vaut que « doute » pour un défaut trouvé par l'IA (mesuré : il rejetait 8 vrais bugs sur 12). L'utilisateur choisit ensuite les défauts à réparer.

### Preuve d'une correction

Un correctif est « prouvé » seulement si un test échoue avant, passe après, et si les tests du dépôt passent toujours.
Un test qui force lui-même une situation (attribut modifié, fonction interne appelée) ne compte pas comme preuve.

Une autre IA relit ensuite chaque correction dont le test a été écrit par l'IA (`repair/patch_judge.py`), avec deux questions séparées : casse-t-elle un comportement voulu, et le bug est-il seulement déplacé ? Un refus la fait passer « à revoir » ; un avis favorable ne prouve rien.

Les rapports enregistrés avant cette règle sont recontrôlés au chargement : leurs corrections prouvées par un test forcé passent « à revoir ».

### Trois façons de lancer une analyse

| Mode | Ce qui change dans le pipeline | Code |
|---|---|---|
| **Trouver et réparer** | D'abord les tests du dépôt déjà rouges : chacun désigne un bug et sert de preuve (échecs dus à la sandbox écartés). Aucun à réparer : pipeline complet ci-dessus | `orchestrator/orchestrator.py` |
| **Symptôme** (test qui échoue ou message d'erreur) | Pas de recherche dans tout le dépôt : la trace d'exécution mène au code fautif, puis réparation et preuve | `analyzer/symptom.py` |
| **Moderniser** | Sans IA : règles Ruff sûres sur une copie ; un fichier qui casse un test est écarté. Jamais compté comme un bug corrigé | `analyzer/modernize.py` |

### Plan d'action

À partir du rapport, `orchestrator/plan.py` classe ce qu'il faut faire en premier. Ce sont des règles fixes, sans IA : le plan ne peut rien inventer.

### Idées mesurées puis écartées

| Idée | Mesure | Décision |
|---|---|---|
| RAG sur le code du dépôt | 45 vrais bugs : bonne fonction dans les 5 premières 32 fois avec les mots, 25 avec des embeddings, 31 avec les deux | Recherche par mots |
| Agent Enquêteur (cherche, lit, teste) | 15 vrais bugs : aucun gain démontré, mesure incomplète avec un modèle | Gardé dans `benchmark/`, non relié |

---

## 2. Les agents & leurs rôles

| # | Agent | Responsable | Entrée | Sortie |
|---|-------|-------------|--------|--------|
| 1 | **Repository Analyzer** | Azza | URL GitHub | `ProjectProfile` |
| 2 | **Detection Agent** | Azza | Code source + Linters | `list[DefectCandidate]` |
| 3 | **Analysis Agent** | Khalil | `DefectCandidate` | `DefectAnalysis` |
| 4 | **Repair Agent** | Khalil | `DefectAnalysis` | `RepairPatch` |
| 5 | **Validation Agent** | Khalil | `RepairPatch` | `ValidationResult` |
| 6 | **Orchestrator** | Khalil | États de tous les agents | Rapport final |

---

## 3. Les contrats de données principaux (Pydantic)

```python
ProjectProfile      # Profil du dépôt analysé
DefectCandidate     # Bug détecté (fichier, ligne, type, confiance)
DefectAnalysis      # Cause racine, sévérité, taxonomie
RepairPatch         # Patch Search/Replace + test de reproduction
ValidationResult    # Résultat pytest (ACCEPTED / REJECTED / REGRESSION / AUDIT_ONLY)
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
├── llm/            # Model Router (Ollama local / fournisseurs cloud)
├── orchestrator/   # Pipeline multi-agents + boucle correction
├── api/            # Backend REST FastAPI
├── skills/         # Skills documentées (CATALOG.md), aussi accessibles par MCP
├── benchmark/      # Évaluation : cas fabriqués, vrais bugs, agent unique
└── tests/          # Tests unitaires du système

frontend/
├── src/
│   ├── pages/
│   │   ├── Landing.jsx     # Accueil
│   │   ├── Overview.jsx    # Tableau de bord
│   │   ├── Analyse.jsx     # URL du dépôt et paramètres d'analyse
│   │   ├── Job.jsx         # Suivi en direct (SSE), choix des défauts, correctifs, validation, export
│   │   ├── History.jsx     # Analyses passées
│   │   ├── Memory.jsx      # Contenu du RAG statique et dynamique
│   │   ├── Evaluation.jsx  # Mesures du benchmark
│   │   └── CiPage.jsx      # Workflow GitHub Actions prêt à copier
│   └── components/         # Dashboard, DefectCard, DiffView, ReviewPanel, ExportBar, ProgressTracker...
└── public/
```

---

## 5. IA Frugale — Model Router

| Tâche | Moteur |
|-------|--------|
| Outils statiques, dépendances, corrections de forme | Aucun modèle (0 token) |
| Recherche dans le RAG statique | Par mots (BM25), aucun modèle |
| Recherche dans la mémoire dynamique | Embeddings locaux de ChromaDB |
| Détection | Cloud gratuit (`gpt-oss-120b`, `gemini-3.5-flash-lite`), secours local `qwen2.5-coder:7b` |
| Tri des défauts | Modèle fort réservé (`TRIAGE_STRONG_MODELS`), sinon cloud rapide (son « bruit » n'élimine rien) ; jamais local : le modèle local classait de vrais bugs en bruit (mesuré) |
| Analyse et correctif | Cloud le plus rapide et le plus fiable du moment, secours local |

Le CdC prévoit OpenRouter. Groq et Gemini, compatibles avec la même API, s'y ajoutent : les quotas gratuits d'un seul
fournisseur ne suffisent pas pour une analyse. La politique se règle avec `ROUTING_POLICY` (`quality`, `frugal`, `local_only`, `cloud_only`).

---

## 6. Règles d'ingénierie

1. **Aucun correctif de l'IA n'est déclaré « prouvé » sans test rouge puis vert**
2. **Aucun dossier vide** dans le dépôt Git
3. **Commits** au format : `T0.3: definir schemas pydantic`
4. **Une branche par sujet**, fusionnée dans `main` après relecture humaine
5. **Sandbox Docker** : code analysé isolé, mémoire, processeur et durée limités
