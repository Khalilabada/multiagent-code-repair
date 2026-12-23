# Benchmark — 2026-12-23 23:13

Configuration : agent=multi, test fourni, TDD d'abord=True, RAG=full, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| bo_4aa77cd | **PROVEN_FIX** | FIXED | True | 0 | 48.8 s |
| do_bca6644 | **PROVEN_FIX** | FIXED | True | 0 | 121.9 s |
| mi_67fcf64 | **MISSED** | None | None | 0 | 293.0 s |

## Métriques

- **treated_rate** : 0.667
- **mean_detection_rank** : 1.0
- **localization_exact_rate** : 1.0
- **mean_line_distance** : 0.0
- **classification_accuracy** : 1.0
- **detection_precision_lower_bound** : 1.0
- **detection_f1** : 0.8
- **patches_produced** : 2
- **wrong_patches** : 0
- **wrong_patches_accepted_by_naive_criterion** : 0
- **wrong_patches_blocked_by_proof** : 0
- **cases** : 3
- **detection_recall** : 0.667
- **proven_fix_rate** : 0.667
- **false_proofs** : 0
- **proof_precision** : 1.0
- **correct_patch_rate** : 0.667
- **unproven_correct** : 0
- **missed** : 1
- **detected_not_treated** : 0
- **avg_seconds** : 154.6
- **avg_extra_defects** : 0.0

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._