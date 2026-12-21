# Benchmark — 2026-12-21 22:01

Configuration : TDD d'abord=True, RAG=True, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| c01_moyenne | **PROVEN_FIX** | FIXED | True | 0 | 103.8 s |
| c02_pagination | **PROVEN_FIX** | FIXED | True | 0 | 86.8 s |
| c03_defaut_mutable | **UNPROVEN_WRONG** | AUDIT_ONLY | False | 1 | 102.1 s |
| c04_seuil_senior | **PROVEN_FIX** | FIXED | True | 0 | 81.6 s |
| c05_division_zero | **PROVEN_FIX** | FIXED | True | 0 | 80.7 s |
| c06_recherche_casse | **PROVEN_FIX** | FIXED | True | 0 | 76.1 s |
| c07_cle_absente | **PROVEN_FIX** | FIXED | True | 0 | 79.0 s |
| c01_moyenne | **PROVEN_FIX** | FIXED | True | 1 | 114.1 s |
| c02_pagination | **PROVEN_FIX** | FIXED | True | 1 | 95.7 s |
| c03_defaut_mutable | **PROVEN_FIX** | FIXED | True | 2 | 130.3 s |
| c04_seuil_senior | **PROVEN_FIX** | FIXED | True | 0 | 71.9 s |
| c05_division_zero | **PROVEN_FIX** | FIXED | True | 0 | 79.3 s |
| c06_recherche_casse | **PROVEN_FIX** | FIXED | True | 0 | 94.9 s |
| c07_cle_absente | **PROVEN_FIX** | FIXED | True | 0 | 158.9 s |

## Métriques

- **detection_precision_lower_bound** : 0.737
- **detection_f1** : 0.848
- **patches_produced** : 14
- **wrong_patches** : 1
- **wrong_patches_accepted_by_naive_criterion** : 1
- **wrong_patches_blocked_by_proof** : 1
- **cases** : 14
- **detection_recall** : 1.0
- **proven_fix_rate** : 0.929
- **false_proofs** : 0
- **proof_precision** : 1.0
- **correct_patch_rate** : 0.929
- **unproven_correct** : 0
- **missed** : 0
- **avg_seconds** : 96.8
- **avg_extra_defects** : 0.4
- **runs** : 2
- **proven_fix_rate_per_run** : [0.857, 1.0]
- **proven_fix_rate_std** : 0.072

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._