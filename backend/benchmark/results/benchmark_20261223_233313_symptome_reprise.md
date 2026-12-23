# Benchmark — 2026-12-23 23:33

Configuration : agent=multi, test fourni, TDD d'abord=True, RAG=full, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| mi_67fcf64 | **NO_FIX** | FAILED | None | 0 | 1104.8 s |

## Métriques

- **treated_rate** : 1.0
- **mean_detection_rank** : None
- **localization_exact_rate** : None
- **mean_line_distance** : None
- **classification_accuracy** : None
- **detection_precision_lower_bound** : 0.0
- **detection_f1** : None
- **patches_produced** : 0
- **wrong_patches** : 0
- **wrong_patches_accepted_by_naive_criterion** : 0
- **wrong_patches_blocked_by_proof** : 0
- **cases** : 1
- **detection_recall** : 0.0
- **proven_fix_rate** : 0.0
- **false_proofs** : 0
- **proof_precision** : None
- **correct_patch_rate** : 0.0
- **unproven_correct** : 0
- **missed** : 0
- **detected_not_treated** : 0
- **avg_seconds** : 1104.8
- **avg_extra_defects** : 0.0

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._