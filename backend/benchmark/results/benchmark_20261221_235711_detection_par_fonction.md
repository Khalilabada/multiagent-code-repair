# Benchmark — 2026-12-21 23:57

Configuration : TDD d'abord=True, RAG=True, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| bo_c1c25da | **MISSED** | None | None | 6 | 474.8 s |
| bo_f5f5cd8 | **UNPROVEN_WRONG** | AUDIT_ONLY | False | 5 | 466.5 s |
| mi_71e070b | **MISSED** | None | None | 2 | 1140.5 s |
| mi_af341af | **MISSED** | None | None | 2 | 627.0 s |

## Métriques

- **detection_precision_lower_bound** : 0.002
- **detection_f1** : 0.003
- **patches_produced** : 1
- **wrong_patches** : 1
- **wrong_patches_accepted_by_naive_criterion** : 1
- **wrong_patches_blocked_by_proof** : 1
- **cases** : 4
- **detection_recall** : 0.25
- **proven_fix_rate** : 0.0
- **false_proofs** : 0
- **proof_precision** : None
- **correct_patch_rate** : 0.0
- **unproven_correct** : 0
- **missed** : 3
- **avg_seconds** : 677.2
- **avg_extra_defects** : 3.8

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._