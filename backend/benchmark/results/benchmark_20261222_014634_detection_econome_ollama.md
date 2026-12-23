# Benchmark — 2026-12-22 01:46

Configuration : TDD d'abord=True, RAG=True, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| bo_c1c25da | **MISSED** | None | None | 6 | 706.4 s |
| bo_f5f5cd8 | **MISSED** | None | None | 6 | 606.9 s |
| mi_71e070b | **MISSED** | None | None | 3 | 752.9 s |
| mi_af341af | **MISSED** | None | None | 6 | 1468.1 s |

## Métriques

- **detection_precision_lower_bound** : 0.0
- **detection_f1** : None
- **patches_produced** : 0
- **wrong_patches** : 0
- **wrong_patches_accepted_by_naive_criterion** : 0
- **wrong_patches_blocked_by_proof** : 0
- **cases** : 4
- **detection_recall** : 0.0
- **proven_fix_rate** : 0.0
- **false_proofs** : 0
- **proof_precision** : None
- **correct_patch_rate** : 0.0
- **unproven_correct** : 0
- **missed** : 4
- **avg_seconds** : 883.6
- **avg_extra_defects** : 5.2

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._