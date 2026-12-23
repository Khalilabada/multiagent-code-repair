# Catalogue de skills

Genere par `python -m skills.catalog` : ne pas editer a la main.

Une skill est un outil d'agent derriere un contrat Pydantic. `run()` ne leve jamais : il retourne un `SkillResult` (`ok`, `output`, `error`, `error_kind`, `duration_s`).

| Skill | Categorie | Responsable | Role |
|---|---|---|---|
| [`preflight_check`](#preflight_check) | detection | Azza | Verifie l'eligibilite du depot (langage, fichier de build) et choisit l'image Docker. |
| [`static_analysis`](#static_analysis) | detection | Azza | Execute le linter du langage (Ruff pour Python) et retourne des DefectCandidate. |
| [`knowledge_search`](#knowledge_search) | retrieval | Azza | Recherche par mots (BM25) dans la base de connaissances statique (RAG). |
| [`root_cause_analysis`](#root_cause_analysis) | analysis | Khalil | Determine la cause racine, la categorie (taxonomie), la severite et la priorite d'un defaut. |
| [`apply_patch`](#apply_patch) | repair | Khalil | Applique un patch Search/Replace dans une copie isolee du depot et retourne son chemin. |
| [`run_tests`](#run_tests) | validation | Khalil | Execute pytest dans la sandbox Docker (sans reseau) avec timeout et retourne le detail. |
| [`prove_fix`](#prove_fix) | validation | Khalil | Prouve ou refuse une correction : test rouge avant, vert apres, tests du depot intacts (sandbox Docker, sans LLM). |

## preflight_check

Verifie l'eligibilite du depot (langage, fichier de build) et choisit l'image Docker.

**Instructions** : A appeler en premier, sur un depot deja clone. Si is_eligible est faux, ne pas continuer le pipeline. Ne modifie rien dans le depot.

**Entree**

| Champ | Type | Requis | Description |
|---|---|---|---|
| `repo_path` | string | oui | Chemin local du depot clone |

**Sortie**

| Champ | Type | Requis | Description |
|---|---|---|---|
| `status` | PreflightStatus | oui |  |
| `is_eligible` | boolean | oui |  |
| `detected_language` | string | oui |  |
| `docker_image` | string | oui |  |
| `build_file` | string | null | non |  |
| `test_command` | string | oui |  |
| `linter_command` | string | oui |  |
| `total_source_files` | integer | non |  |
| `message` | string | null | non |  |

## static_analysis

Execute le linter du langage (Ruff pour Python) et retourne des DefectCandidate.

**Instructions** : Sortie = signaux du linter uniquement (pas de LLM). Les fichiers de tests sont exclus par defaut car ils servent de juge a la validation. Lecture seule.

**Entree**

| Champ | Type | Requis | Description |
|---|---|---|---|
| `repo_path` | string | oui | Chemin local du depot |
| `language` | string | non | python | javascript | java | go |
| `include_tests` | boolean | non | Inclure les fichiers de tests (exclus par defaut) |

**Sortie**

| Champ | Type | Requis | Description |
|---|---|---|---|
| `count` | integer | oui |  |
| `defects` | list[DefectCandidate] | oui |  |

## knowledge_search

Recherche par mots (BM25) dans la base de connaissances statique (RAG).

**Instructions** : Retourne les fiches les plus proches avec leur score de pertinence ; liste vide si la base n'est pas indexee. A utiliser pour enrichir un prompt d'analyse ou de reparation.

**Entree**

| Champ | Type | Requis | Description |
|---|---|---|---|
| `query` | string | oui | Texte de recherche (regle, erreur, extrait de code) |
| `language` | string | null | non | Filtre de langage (les fiches universelles sont incluses) |
| `n_results` | integer | non | Nombre maximal de fiches |

**Sortie**

| Champ | Type | Requis | Description |
|---|---|---|---|
| `count` | integer | oui |  |
| `documents` | list[object] | oui |  |

## root_cause_analysis

Determine la cause racine, la categorie (taxonomie), la severite et la priorite d'un defaut.

**Instructions** : Appelle un LLM (cloud puis local) enrichi par le RAG ; si aucun LLM n'est disponible, repli statique marque dans model_used. Renseigner `feedback` lors d'une nouvelle tentative pour reviser le diagnostic.

**Entree**

| Champ | Type | Requis | Description |
|---|---|---|---|
| `candidate` | DefectCandidate | oui |  |
| `feedback` | string | non | Retour de l'iteration precedente (patch refuse, trace pytest) |

**Sortie**

| Champ | Type | Requis | Description |
|---|---|---|---|
| `defect_id` | string | oui | ID du DefectCandidate analysé (ex: DEF-001) |
| `root_cause` | string | oui | Cause racine identifiée (RCA) |
| `probable_cause` | string | oui | Hypothèse principale sur l'origine du bug |
| `affected_function` | string | oui | Fonction / méthode / classe impactée |
| `impact` | string | oui | Conséquence concrète sur l'exécution ou la sécurité |
| `taxonomy` | TaxonomyCategory | oui | Catégorie taxonomique du défaut |
| `cwe_id` | string | null | non | Identifiant CWE associé (ex: CWE-476) |
| `severity` | Severity | oui | Niveau de sévérité : LOW / MEDIUM / HIGH / CRITICAL |
| `priority` | integer | oui | Priorité de correction de 1 (urgent) à 10 (faible) |
| `confidence` | number | oui | Confiance de l'analyse entre 0.0 et 1.0 |
| `suggested_fix` | string | oui | Stratégie de correction recommandée |
| `fix_complexity` | string | non | Complexité estimée : LOW / MEDIUM / HIGH |
| `model_used` | string | non | Modèle LLM utilisé pour l'analyse |
| `rag_context_used` | boolean | non | Indique si le RAG a enrichi l'analyse |

## apply_patch

Applique un patch Search/Replace dans une copie isolee du depot et retourne son chemin.

**Instructions** : Le depot d'origine n'est JAMAIS modifie (copie dans workspace_temp, protection contre la traversee de chemin). Le chemin retourne (isolated_repo_path) reste sur disque pour la validation : l'appelant doit le supprimer ensuite (IsolatedPatcher.cleanup). Echec si search_block est introuvable.

**Entree**

| Champ | Type | Requis | Description |
|---|---|---|---|
| `repo_path` | string | oui | Depot SOURCE : il n'est jamais modifie, le patch va dans une copie |
| `patch` | RepairPatch | oui |  |
| `write_repro_test` | boolean | non | Ecrire aussi le test de reproduction dans la copie |

**Sortie**

| Champ | Type | Requis | Description |
|---|---|---|---|
| `success` | boolean | oui |  |
| `patch_id` | string | oui |  |
| `defect_id` | string | oui |  |
| `isolated_repo_path` | string | oui |  |
| `modified_file` | string | null | non |  |
| `repro_test_path` | string | null | non |  |
| `message` | string | oui |  |

## run_tests

Execute pytest dans la sandbox Docker (sans reseau) avec timeout et retourne le detail.

**Instructions** : timed_out=true si le delai est depasse (jamais de blocage). Docker doit etre disponible. Un test passe est dans passed_tests ; un test en echec ou en erreur dans failed_tests. Avec test_code : executer d'un coup de nombreux cas limites (un test par cas) au lieu de deviner leur resultat.

**Entree**

| Champ | Type | Requis | Description |
|---|---|---|---|
| `workspace` | string | oui | Dossier contenant le code et les tests a executer |
| `targets` | array | null | non | Fichiers/tests pytest cibles (tout si absent) |
| `ignore` | array | null | non | Fichiers a exclure de la collecte |
| `deps_dir` | string | null | non | Dossier des dependances deja installees |
| `timeout_s` | integer | non | Temps maximal de l'execution (secondes) |
| `test_code` | string | null | non | Fichier pytest ecrit par l'agent, seul execute, dans une COPIE du depot (workspace = chemin absolu du depot ; dependances installees ; targets, ignore, deps_dir ignores) |

**Sortie**

| Champ | Type | Requis | Description |
|---|---|---|---|
| `passed` | integer | non |  |
| `failed` | integer | non |  |
| `errors` | integer | non |  |
| `skipped` | integer | non |  |
| `passed_tests` | list[string] | non | IDs pytest des tests réussis |
| `failed_tests` | list[string] | non | IDs des tests en échec ou en erreur |
| `exit_code` | integer | non | Code de sortie pytest (0 OK, 1 échecs, 2 interrompu, 5 aucun test) |
| `timed_out` | boolean | non |  |
| `mode` | string | non | docker | local |
| `duration_seconds` | number | non |  |
| `progress_percent` | integer | null | non | Avancement de la suite à l'interruption (timeout), si connu |
| `output` | string | non | Fin de la sortie pytest (traces) |

## prove_fix

Prouve ou refuse une correction : test rouge avant, vert apres, tests du depot intacts (sandbox Docker, sans LLM).

**Instructions** : Seul ce verdict permet de dire qu'un bug est corrige. Le depot n'est JAMAIS modifie : appliquer la correction soi-meme ensuite. Le test passe par les fonctions publiques, comme un utilisateur ; la valeur attendue vient de la documentation ou des tests du depot, pas d'une supposition. Si proven=false, lire reason et details ; apres 3 refus, abandonner et presenter le bug comme non prouve. Python seulement. Dure de quelques secondes a plusieurs minutes.

**Entree**

| Champ | Type | Requis | Description |
|---|---|---|---|
| `repo_path` | string | oui | Chemin ABSOLU du depot (code d'origine, sans la correction) |
| `file_path` | string | oui | Fichier Python a corriger, relatif au depot |
| `search_block` | string | oui | Code actuel a remplacer, recopie exactement, present une seule fois |
| `replace_block` | string | oui | Code corrige |
| `test_code` | string | oui | Fichier pytest complet : echoue sur le code actuel, passe apres correction |
| `description` | string | oui | Le bug : entree, resultat obtenu, resultat attendu |

**Sortie**

| Champ | Type | Requis | Description |
|---|---|---|---|
| `proven` | boolean | oui | Vrai seulement si le test passe de rouge a vert sans regression constatee |
| `level` | string | null | non | L3 : regressions verifiees | L2 : pas (toutes) verifiees |
| `reason` | string | oui |  |
| `details` | string | non | Trace pytest utile pour corriger le test ou le patch |
| `regressed_tests` | list[string] | non |  |

## Utilisation

```python
from skills import default_registry

reg = default_registry()
res = reg.invoke("static_analysis", {"repo_path": "chemin/du/depot"})
if res.ok:
    print(res.output["count"])
else:
    print(res.error_kind, res.error)
```

`reg.tool_specs()` retourne les specifications (nom, description, schema JSON) a donner a un agent LLM.
