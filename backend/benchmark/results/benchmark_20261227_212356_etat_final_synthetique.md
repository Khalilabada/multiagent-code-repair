# Benchmark — 2026-12-27 21:23

Configuration : agent=multi, TDD d'abord=True, RAG=full, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| c01_moyenne | **PROVEN_FIX** | FIXED | True | 0 | 135.8 s |
| c02_pagination | **PROVEN_FIX** | FIXED | True | 0 | 147.1 s |
| c03_defaut_mutable | **PROVEN_FIX** | FIXED | True | 0 | 201.5 s |
| c04_seuil_senior | **PROVEN_FIX** | FIXED | True | 0 | 107.0 s |
| c05_division_zero | **PROVEN_FIX** | FIXED | True | 0 | 90.6 s |
| c06_recherche_casse | **PROVEN_FIX** | FIXED | True | 0 | 77.6 s |
| c07_cle_absente | **PROVEN_FIX** | FIXED | True | 0 | 102.8 s |

## Métriques

- **treated_rate** : 1.0
- **mean_detection_rank** : 1.0
- **localization_exact_rate** : 1.0
- **mean_line_distance** : 0.0
- **classification_accuracy** : 0.857
- **detection_precision_lower_bound** : 0.7
- **detection_f1** : 0.824
- **patches_produced** : 7
- **wrong_patches** : 0
- **wrong_patches_accepted_by_naive_criterion** : 0
- **wrong_patches_blocked_by_proof** : 0
- **cases** : 7
- **detection_recall** : 1.0
- **proven_fix_rate** : 1.0
- **false_proofs** : 0
- **proof_precision** : 1.0
- **correct_patch_rate** : 1.0
- **unproven_correct** : 0
- **missed** : 0
- **detected_not_treated** : 0
- **avg_seconds** : 123.2
- **avg_extra_defects** : 0.0

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._