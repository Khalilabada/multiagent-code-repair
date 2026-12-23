# Benchmark — 2026-12-23 15:10

Configuration : agent=unique, TDD d'abord=True, RAG=full, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| bo_4aa77cd | **MISSED** | None | None | 1 | 4.8 s |
| bo_c1c25da | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 4 | 5.7 s |
| bo_ead236e | **MISSED** | None | None | 1 | 7.6 s |
| bo_f5f5cd8 | **MISSED** | None | None | 1 | 3.8 s |
| do_bca6644 | **MISSED** | None | None | 0 | 2.3 s |
| mi_67fcf64 | **MISSED** | None | None | 1 | 5.0 s |
| mi_71e070b | **MISSED** | None | None | 0 | 2.1 s |
| mi_af341af | **MISSED** | None | None | 0 | 2.8 s |
| mi_b0aa91e | **MISSED** | None | None | 1 | 4.8 s |
| mi_cca3294 | **MISSED** | None | None | 0 | 8.4 s |
| sq_111b35c | **MISSED** | None | None | 1 | 3.0 s |
| sq_f66d12c | **MISSED** | None | None | 0 | 3.3 s |

## Métriques

- **treated_rate** : 0.083
- **mean_detection_rank** : 3.0
- **localization_exact_rate** : 1.0
- **mean_line_distance** : 0.0
- **classification_accuracy** : 1.0
- **detection_precision_lower_bound** : 0.091
- **detection_f1** : 0.087
- **patches_produced** : 1
- **wrong_patches** : 0
- **wrong_patches_accepted_by_naive_criterion** : 0
- **wrong_patches_blocked_by_proof** : 0
- **cases** : 12
- **detection_recall** : 0.083
- **proven_fix_rate** : 0.0
- **false_proofs** : 0
- **proof_precision** : None
- **correct_patch_rate** : 0.083
- **unproven_correct** : 1
- **missed** : 11
- **detected_not_treated** : 0
- **avg_seconds** : 4.5
- **avg_extra_defects** : 0.8

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._