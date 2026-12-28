# Benchmark — 2026-12-28 01:27

Configuration : agent=multi, TDD d'abord=True, RAG=none, validation=True, max_defects=6, itérations=2

| Cas | Verdict | Statut pipeline | Patch correct (oracle) | Défauts traités en plus | Durée |
|---|---|---|---|---|---|
| c01_moyenne | **PROVEN_FIX** | FIXED | True | 0 | 99.8 s |
| c02_pagination | **PROVEN_FIX** | FIXED | True | 0 | 48.7 s |
| c03_defaut_mutable | **PROVEN_FIX** | FIXED | True | 0 | 106.6 s |
| c04_seuil_senior | **PROVEN_FIX** | FIXED | True | 0 | 90.0 s |
| c05_division_zero | **PROVEN_FIX** | FIXED | True | 0 | 38.6 s |
| c06_recherche_casse | **PROVEN_FIX** | FIXED | True | 0 | 142.4 s |
| c07_cle_absente | **PROVEN_FIX** | FIXED | True | 0 | 91.0 s |

## Métriques

- **treated_rate** : 1.0
- **mean_detection_rank** : 1.0
- **localization_exact_rate** : 1.0
- **mean_line_distance** : 0.0
- **classification_accuracy** : 0.857
- **detection_precision_lower_bound** : 0.778
- **detection_f1** : 0.875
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
- **avg_seconds** : 88.2
- **avg_extra_defects** : 0.0

_Fausse preuve = correction déclarée prouvée alors que l'oracle indépendant échoue._