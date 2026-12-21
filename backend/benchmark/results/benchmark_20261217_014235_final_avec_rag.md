# Benchmark — 2026-12-17 01:42

Configuration : TDD d'abord=True, RAG=True, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| c01_moyenne | **PROVEN_FIX** | FIXED | True | 0 | 105.8 s |
| c02_pagination | **PROVEN_FIX** | FIXED | True | 0 | 109.8 s |
| c03_defaut_mutable | **PROVEN_FIX** | FIXED | True | 0 | 171.1 s |
| c04_seuil_senior | **PROVEN_FIX** | FIXED | True | 0 | 230.5 s |
| c05_division_zero | **PROVEN_FIX** | FIXED | True | 0 | 206.2 s |
| c06_recherche_casse | **PROVEN_FIX** | FIXED | True | 0 | 209.4 s |
| c07_cle_absente | **PROVEN_FIX** | FIXED | True | 0 | 206.2 s |

## Métriques

- **cases** : 7
- **detection_recall** : 1.0
- **proven_fix_rate** : 1.0
- **false_proofs** : 0
- **proof_precision** : 1.0
- **correct_patch_rate** : 1.0
- **unproven_correct** : 0
- **missed** : 0
- **avg_seconds** : 177.0
- **avg_extra_defects** : 0.0

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._