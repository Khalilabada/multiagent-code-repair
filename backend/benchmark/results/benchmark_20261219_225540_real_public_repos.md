# Benchmark — 2026-12-19 22:55

Configuration : TDD d'abord=True, RAG=True, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| bo_c1c25da | **MISSED** | None | None | 6 | 533.7 s |
| bo_f5f5cd8 | **MISSED** | None | None | 6 | 413.9 s |
| mi_71e070b | **MISSED** | None | None | 0 | 18.1 s |
| mi_af341af | **MISSED** | None | None | 0 | 56.2 s |

## Métriques

- **cases** : 4
- **detection_recall** : 0.0
- **proven_fix_rate** : 0.0
- **false_proofs** : 0
- **proof_precision** : None
- **correct_patch_rate** : 0.0
- **unproven_correct** : 0
- **missed** : 4
- **avg_seconds** : 255.5
- **avg_extra_defects** : 3.0

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._