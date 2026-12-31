# Benchmark — 2026-12-28 01:14

Configuration : agent=unique, TDD d'abord=True, RAG=full, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| c01_moyenne | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.9 s |
| c02_pagination | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.4 s |
| c03_defaut_mutable | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.5 s |
| c04_seuil_senior | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.8 s |
| c05_division_zero | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.4 s |
| c06_recherche_casse | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.4 s |
| c07_cle_absente | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.4 s |
| c01_moyenne | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.7 s |
| c02_pagination | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.4 s |
| c03_defaut_mutable | **UNPROVEN_WRONG** | AUDIT_ONLY | False | 1 | 0.5 s |
| c04_seuil_senior | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 2.0 s |
| c05_division_zero | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.4 s |
| c06_recherche_casse | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.5 s |
| c07_cle_absente | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.6 s |
| c01_moyenne | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.6 s |
| c02_pagination | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 1 | 0.9 s |
| c03_defaut_mutable | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.6 s |
| c04_seuil_senior | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.6 s |
| c05_division_zero | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.6 s |
| c06_recherche_casse | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.5 s |
| c07_cle_absente | **UNPROVEN_CORRECT** | AUDIT_ONLY | True | 0 | 0.7 s |

## Métriques

- **treated_rate** : 1.0
- **mean_detection_rank** : 1.0
- **localization_exact_rate** : 0.857
- **mean_line_distance** : 0.29
- **classification_accuracy** : 0.952
- **detection_precision_lower_bound** : 0.913
- **detection_f1** : 0.955
- **patches_produced** : 21
- **wrong_patches** : 1
- **wrong_patches_accepted_by_naive_criterion** : 1
- **wrong_patches_blocked_by_proof** : 1
- **cases** : 21
- **detection_recall** : 1.0
- **proven_fix_rate** : 0.0
- **false_proofs** : 0
- **proof_precision** : None
- **correct_patch_rate** : 0.952
- **unproven_correct** : 20
- **missed** : 0
- **detected_not_treated** : 0
- **avg_seconds** : 0.6
- **avg_extra_defects** : 0.1
- **runs** : 3
- **proven_fix_rate_per_run** : [0.0, 0.0, 0.0]
- **proven_fix_rate_std** : 0.0

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._