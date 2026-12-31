# Benchmark — 2026-12-31 09:53

Configuration : agent=multi, test fourni, TDD d'abord=True, RAG=full, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| bo_c1c25da | **PROVEN_FIX** | FIXED | True | 0 | 49.6 s |
| sq_111b35c | **NO_FIX** | FAILED | None | 0 | 183.0 s |

## Métriques

- **treated_rate** : 1.0
- **mean_detection_rank** : 1.0
- **localization_exact_rate** : 1.0
- **mean_line_distance** : 0.0
- **classification_accuracy** : 1.0
- **detection_precision_lower_bound** : 0.5
- **detection_f1** : 0.5
- **patches_produced** : 1
- **wrong_patches** : 0
- **wrong_patches_accepted_by_naive_criterion** : 0
- **wrong_patches_blocked_by_proof** : 0
- **cases** : 2
- **detection_recall** : 0.5
- **proven_fix_rate** : 0.5
- **false_proofs** : 0
- **proof_precision** : 1.0
- **correct_patch_rate** : 0.5
- **unproven_correct** : 0
- **missed** : 0
- **detected_not_treated** : 0
- **avg_seconds** : 116.3
- **avg_extra_defects** : 0.0

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._