# Benchmark — 2026-12-17 01:00

Configuration : TDD d'abord=True, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| c01_moyenne | **PROVEN_FIX** | FIXED | True | 0 | 95.5 s |
| c02_pagination | **PROVEN_FIX** | FIXED | True | 0 | 106.1 s |
| c03_defaut_mutable | **PROVEN_FIX** | FIXED | True | 0 | 101.0 s |
| c04_seuil_senior | **PROVEN_FIX** | FIXED | True | 0 | 107.8 s |
| c05_division_zero | **PROVEN_FIX** | FIXED | True | 0 | 149.0 s |
| c06_recherche_casse | **MISSED** | None | None | 0 | 4.1 s |
| c07_cle_absente | **PROVEN_FIX** | FIXED | True | 0 | 103.2 s |

## Métriques

- **cases** : 7
- **detection_recall** : 0.857
- **proven_fix_rate** : 0.857
- **false_proofs** : 0
- **proof_precision** : 1.0
- **correct_patch_rate** : 0.857
- **unproven_correct** : 0
- **missed** : 1
- **avg_seconds** : 95.2
- **avg_extra_defects** : 0.0

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._