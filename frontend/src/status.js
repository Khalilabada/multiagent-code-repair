/** Ordre et couleurs des barres de bilan (mêmes couleurs que la scène 3D). */
export const OUTCOME_BAR = [
  ['FIXED', 'bg-proven'],
  ['AUDIT_ONLY', 'bg-pending'],
  ['FAILED', 'bg-found'],
  ['SKIPPED', 'bg-slate-300'],
]

/** proprietaire/depot, ou le nom du dossier pour un dépôt local. */
export const repoName = (url) => {
  const parts = (url || '').replace(/\.git$/, '').split(/[\\/]/).filter(Boolean)
  return /^https?:/.test(url || '') ? parts.slice(2).join('/') : parts.at(-1) || ''
}

export const STATUS = {
  FIXED: { label: 'Corrigé et prouvé', cls: 'bg-emerald-50 text-emerald-800 ring-1 ring-inset ring-emerald-200' },
  AUDIT_ONLY: { label: 'À revoir (non prouvé)', cls: 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-200' },
  FAILED: { label: 'Échec', cls: 'bg-red-50 text-red-800 ring-1 ring-inset ring-red-200' },
  SKIPPED: { label: 'Non traité', cls: 'bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-200' },
}

// Échelle de preuve (backend/orchestrator/evidence.py)
export const EVIDENCE = {
  L3: { cls: 'bg-emerald-700 text-white', short: 'L3 · prouvé' },
  L2: { cls: 'bg-emerald-100 text-emerald-900', short: 'L2 · prouvé partiellement' },
  L1: { cls: 'bg-amber-100 text-amber-900', short: 'L1 · non prouvé' },
  L0: { cls: 'bg-slate-200 text-slate-800', short: 'L0 · syntaxe seule' },
}

/** Les agents du cahier des charges (section 6), dans l'ordre du pipeline. */
export const AGENTS = [
  { key: 'INGESTION', icon: 'repo', name: 'Repository Analyzer', role: 'Clone le dépôt et construit son profil' },
  { key: 'DETECTION', icon: 'search', name: 'Detection Agent', role: 'Ruff, mypy, Semgrep et IA : candidats de défauts' },
  { key: 'ANALYSIS', icon: 'layers', name: 'Analysis Agent', role: 'Cause racine, gravité, priorité' },
  { key: 'REPAIR', icon: 'wrench', name: 'Repair Agent', role: 'Test rouge d’abord, puis correctif' },
  { key: 'VALIDATION', icon: 'flask', name: 'Validation Agent', role: 'Docker + pytest, détection de régressions' },
  { key: 'ORCHESTRATOR', icon: 'cpu', name: 'Orchestrator', role: 'Coordonne, borne les itérations' },
]
