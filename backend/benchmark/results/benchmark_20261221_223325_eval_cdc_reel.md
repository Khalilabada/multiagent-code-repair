# Benchmark — 2026-12-21 22:33

Configuration : TDD d'abord=True, RAG=True, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| bo_c1c25da | **MISSED** | None | None | 6 | 414.7 s |
| bo_f5f5cd8 | **MISSED** | None | None | 6 | 450.8 s |
| mi_71e070b | **MISSED** | None | None | 0 | 32.7 s |
| mi_af341af | **MISSED** | None | None | 0 | 107.1 s |
| bo_c1c25da | **MISSED** | None | None | 6 | 440.9 s |
| bo_f5f5cd8 | **MISSED** | None | None | 6 | 335.1 s |
| mi_71e070b | **MISSED** | None | None | 0 | 42.5 s |
| mi_af341af | **MISSED** | None | None | 0 | 59.1 s |

## Métriques

- **detection_precision_lower_bound** : 0.0
- **detection_f1** : None
- **patches_produced** : 0
- **wrong_patches** : 0
- **wrong_patches_accepted_by_naive_criterion** : 0
- **wrong_patches_blocked_by_proof** : 0
- **cases** : 8
- **detection_recall** : 0.0
- **proven_fix_rate** : 0.0
- **false_proofs** : 0
- **proof_precision** : None
- **correct_patch_rate** : 0.0
- **unproven_correct** : 0
- **missed** : 8
- **avg_seconds** : 235.4
- **avg_extra_defects** : 3.0
- **runs** : 2
- **proven_fix_rate_per_run** : [0.0, 0.0]
- **proven_fix_rate_std** : 0.0

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._