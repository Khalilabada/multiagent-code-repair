# Benchmark — 2026-12-17 01:09

Configuration : TDD d'abord=False, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| c01_moyenne | **PROVEN_FIX** | FIXED | True | 0 | 85.1 s |
| c02_pagination | **PROVEN_FIX** | FIXED | True | 0 | 137.4 s |
| c03_defaut_mutable | **PROVEN_FIX** | FIXED | True | 0 | 57.2 s |
| c04_seuil_senior | **PROVEN_FIX** | FIXED | True | 0 | 64.8 s |
| c05_division_zero | **PROVEN_FIX** | FIXED | True | 0 | 85.2 s |
| c06_recherche_casse | **MISSED** | None | None | 0 | 4.2 s |
| c07_cle_absente | **PROVEN_FIX** | FIXED | True | 0 | 108.2 s |

## Métriques

- **cases** : 7
- **detection_recall** : 0.857
- **proven_fix_rate** : 0.857
- **false_proofs** : 0
- **proof_precision** : 1.0
- **correct_patch_rate** : 0.857
- **unproven_correct** : 0
- **missed** : 1
- **avg_seconds** : 77.4
- **avg_extra_defects** : 0.0

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._