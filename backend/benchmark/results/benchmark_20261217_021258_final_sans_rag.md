# Benchmark — 2026-12-17 02:12

Configuration : TDD d'abord=True, RAG=False, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| c01_moyenne | **PROVEN_FIX** | FIXED | True | 0 | 205.3 s |
| c02_pagination | **PROVEN_FIX** | FIXED | True | 0 | 213.3 s |
| c03_defaut_mutable | **PROVEN_FIX** | FIXED | True | 1 | 372.2 s |
| c04_seuil_senior | **PROVEN_FIX** | FIXED | True | 0 | 252.5 s |
| c05_division_zero | **PROVEN_FIX** | FIXED | True | 0 | 249.2 s |
| c06_recherche_casse | **PROVEN_FIX** | FIXED | True | 0 | 270.0 s |
| c07_cle_absente | **PROVEN_FIX** | FIXED | True | 0 | 229.6 s |

## Métriques

- **cases** : 7
- **detection_recall** : 1.0
- **proven_fix_rate** : 1.0
- **false_proofs** : 0
- **proof_precision** : 1.0
- **correct_patch_rate** : 1.0
- **unproven_correct** : 0
- **missed** : 0
- **avg_seconds** : 256.0
- **avg_extra_defects** : 0.1

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._