import { useEffect, useState } from 'react'
import { errorMessage, listBenchmarks } from '../api.js'

const RAG = { none: 'sans RAG', static: 'RAG statique seul', full: 'RAG statique et dynamique' }
const pct = (v) => (v == null ? 'non mesuré' : `${(v * 100).toLocaleString('fr-FR', { maximumFractionDigits: 1 })} %`)
const num = (v, unit = '') => (v == null ? 'non mesuré' : `${v.toLocaleString('fr-FR')}${unit}`)

// Critères du cahier des charges, section 15
const METRICS = [
  ['Détection', [
    ['Rappel : bugs connus retrouvés', (s) => pct(s.detection_recall)],
    ['Précision (borne basse)', (s) => pct(s.detection_precision_lower_bound)],
    ['Score F1', (s) => num(s.detection_f1)],
    ['Rang moyen du bug dans la liste', (s) => num(s.mean_detection_rank)],
  ]],
  ['Localisation et classification', [
    ['Ligne exacte', (s) => pct(s.localization_exact_rate)],
    ['Écart moyen', (s) => num(s.mean_line_distance, ' ligne(s)')],
    ['Bon type de défaut', (s) => pct(s.classification_accuracy)],
  ]],
  ['Correction et preuve', [
    ['Corrigés et prouvés', (s) => pct(s.proven_fix_rate)],
    ['Fausses preuves', (s) => num(s.false_proofs)],
    ['Mauvais correctifs bloqués', (s) => num(s.wrong_patches_blocked_by_proof)],
    ['Durée moyenne par cas', (s) => num(s.avg_seconds, ' s')],
  ]],
]
const VERDICT = {
  PROVEN_FIX: ['Corrigé et prouvé', 'bg-proven'],
  UNPROVEN_CORRECT: ['Correct, non prouvé', 'bg-pending'],
  UNPROVEN_WRONG: ['Mauvais correctif, bloqué', 'bg-pending'],
  NO_FIX: ['Aucun correctif', 'bg-found'],
  NOT_TREATED: ['Détecté, non traité', 'bg-slate-400'],
  MISSED: ['Bug non trouvé', 'bg-found'],
  FALSE_PROOF: ['Fausse preuve', 'bg-found'],
}

// Référence à comparer, pas le système : un seul appel IA, sans preuve
const single = (meta) => meta.agent === 'unique'

function configuration(meta) {
  if (single(meta)) return 'un seul appel IA, sans agents ni preuve : sert de comparaison'
  const rag = RAG[meta.rag] || (meta.rag === false ? 'sans RAG statique' : meta.rag ? 'avec RAG' : 'RAG non précisé')
  return `${rag}, ${meta.tdd_first ? "test d'abord" : "sans test d'abord"}, ${meta.iterations} itérations au plus${meta.agent?.includes('test fourni') ? ', test fourni' : ''}`
}

function Bar({ label, value, tone }) {
  return (
    <div className="grid grid-cols-[4.5rem_1fr_3.5rem] items-center gap-3 text-xs text-slate-600">
      <span>{label}</span>
      <span className="h-2.5 rounded-sm bg-slate-100">
        <span className={`block h-full rounded-sm ${tone}`} style={{ width: `${(value || 0) * 100}%` }} />
      </span>
      <span className="text-right tabular-nums text-slate-900">{value == null ? 'n. m.' : `${Math.round(value * 100)} %`}</span>
    </div>
  )
}

export default function Evaluation() {
  const [runs, setRuns] = useState(null)
  const [error, setError] = useState('')
  const [picked, setPicked] = useState(null)
  useEffect(() => {
    let alive = true
    listBenchmarks().then((r) => alive && setRuns(r)).catch((e) => alive && setError(errorMessage(e)))
    return () => { alive = false }
  }, [])
  const run = runs?.find((r) => r.id === picked) || runs?.find((r) => !single(r.meta)) || runs?.[0]
  // Avant l'isolation, meta.rag était un booléen : ces mesures partageaient la mémoire de l'application
  const shared = run && typeof run.meta.rag !== 'string'

  return (
    <div className="space-y-8">
      <div>
        <h1 className="page-title">Évaluation</h1>
        <p className="mt-1 max-w-2xl text-slate-600">
          Le système est lancé sur des bugs déjà connus, puis jugé par un test caché qu'il ne voit jamais.
        </p>
      </div>
      {error && <p role="alert" className="alert-error">{error}</p>}
      {!runs && !error && <p className="text-sm text-slate-500">Chargement...</p>}
      {runs?.length === 0 && (
        <div className="card p-8 text-sm text-slate-600">
          Aucune mesure enregistrée. Dans le dossier backend, lancez <code className="font-mono">python -m benchmark.run_benchmark</code>.
        </div>
      )}
      {run && (
        <div className="grid items-start gap-6 lg:grid-cols-[20rem_1fr]">
          <ul className="space-y-2" aria-label="Mesures enregistrées">
            {runs.map((r) => (
              <li key={r.id}>
                <button type="button" aria-pressed={r.id === run.id} onClick={() => setPicked(r.id)}
                  className={`w-full rounded-xl border bg-white p-4 text-left transition ${r.id === run.id ? 'border-ink-900 ring-1 ring-ink-900' : 'border-slate-200 hover:border-slate-400'}`}>
                  <span className="block text-sm font-semibold text-slate-900">{r.real ? 'Vrais bugs' : 'Bugs fabriqués'}, {r.rows.length} essai(s)</span>
                  <span className="mb-3 block text-xs text-slate-500">
                    {r.meta.date}{single(r.meta) && ' · un seul agent'}{r.meta.agent?.includes('test fourni') && ' · test fourni'}
                  </span>
                  <Bar label="Détectés" value={r.summary.detection_recall} tone="bg-slate-700" />
                  <Bar label="Prouvés" value={r.summary.proven_fix_rate} tone="bg-proven" />
                </button>
              </li>
            ))}
          </ul>
          <div className="space-y-6">
            <section className="card p-6">
              <h2 className="text-lg font-semibold">{run.real ? 'Vrais bugs de projets publics' : 'Bugs fabriqués pour le test'}</h2>
              <p className="text-sm text-slate-600">{run.meta.date}, {configuration(run.meta)}</p>
              {shared && (
                <p className="mt-4 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm leading-6 text-amber-900">
                  Mesure à refaire : elle partageait la mémoire de l'application, qui pouvait contenir des corrections de
                  ces mêmes cas. Les nouvelles mesures partent d'une mémoire vide.
                </p>
              )}
              <div className="mt-6 grid gap-x-10 gap-y-6 md:grid-cols-2">
                {METRICS.map(([title, rows]) => (
                  <div key={title}>
                    <h3 className="font-semibold">{title}</h3>
                    <dl className="mt-2 divide-y divide-slate-100 text-sm">
                      {rows.map(([label, get]) => {
                        const value = get(run.summary)
                        return (
                          <div key={label} className="flex justify-between gap-4 py-2">
                            <dt className="text-slate-600">{label}</dt>
                            <dd className={`text-right tabular-nums ${value === 'non mesuré' ? 'text-slate-500' : 'font-semibold text-slate-900'}`}>{value}</dd>
                          </div>
                        )
                      })}
                    </dl>
                  </div>
                ))}
              </div>
            </section>
            <section className="card overflow-x-auto">
              <table className="w-full min-w-[28rem] text-left text-sm">
                <thead className="border-b border-slate-200 text-slate-500">
                  <tr><th className="px-6 py-3 font-medium">Cas</th><th className="px-6 py-3 font-medium">Résultat</th><th className="px-6 py-3 text-right font-medium">Durée</th></tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {run.rows.map((r, i) => {
                    const [label, bg] = VERDICT[r.verdict] || [r.verdict, 'bg-slate-400']
                    return (
                      <tr key={i}>
                        <td className="px-6 py-3 font-mono text-xs">{r.case}</td>
                        <td className="px-6 py-3"><span className={`mr-3 inline-block h-2.5 w-5 rounded-sm ${bg}`} />{label}</td>
                        <td className="px-6 py-3 text-right tabular-nums">{Math.round(r.seconds || 0)} s</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </section>
          </div>
        </div>
      )}
    </div>
  )
}
