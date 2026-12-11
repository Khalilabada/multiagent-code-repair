const STEPS = [
  { key: 'INGESTION', label: 'Analyse du dépôt', agent: 'Repository Analyzer' },
  { key: 'DETECTION', label: 'Détection', agent: 'Detection Agent' },
  { key: 'BASELINE', label: 'Tests d’origine', agent: 'Validation Agent' },
  { key: 'REPAIR', label: 'Réparation', agent: 'Analysis · Repair · Validation' },
  { key: 'REPORT', label: 'Rapport', agent: 'Orchestrateur' },
]

function stepState(index, stage, finished, failed) {
  if (finished) return failed && STEPS[index].key === stage ? 'failed' : 'done'
  const current = STEPS.findIndex((s) => s.key === stage)
  if (current === -1) return 'todo'
  if (index < current) return 'done'
  return index === current ? 'active' : 'todo'
}

const DOT = {
  done: 'bg-emerald-500 text-white',
  active: 'bg-indigo-600 text-white animate-pulse',
  failed: 'bg-red-500 text-white',
  todo: 'bg-slate-200 text-slate-500',
}

/** Étapes du pipeline, barre de progression et journal des événements en direct. */
export default function ProgressTracker({ stage, progress, events, finished, failed }) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
      <ol className="grid gap-4 sm:grid-cols-5">
        {STEPS.map((s, i) => {
          const state = stepState(i, stage, finished, failed)
          return (
            <li key={s.key} className="flex items-start gap-3">
              <span
                className={`mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-bold ${DOT[state]}`}
              >
                {state === 'done' ? '✓' : state === 'failed' ? '!' : i + 1}
              </span>
              <div>
                <p className={`text-sm font-medium ${state === 'todo' ? 'text-slate-400' : 'text-slate-800'}`}>
                  {s.label}
                </p>
                <p className="text-xs text-slate-400">{s.agent}</p>
              </div>
            </li>
          )
        })}
      </ol>

      <div className="mt-5">
        <div className="mb-1 flex justify-between text-xs text-slate-500">
          <span>Progression</span>
          <span>{progress}%</span>
        </div>
        <div className="h-2 overflow-hidden rounded-full bg-slate-100">
          <div
            className={`h-full rounded-full transition-all duration-500 ${failed ? 'bg-red-500' : 'bg-indigo-600'}`}
            style={{ width: `${progress}%` }}
          />
        </div>
      </div>

      <div className="mt-5">
        <p className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-500">Journal des agents</p>
        <ul className="max-h-56 space-y-1 overflow-y-auto rounded-lg bg-slate-900 p-3 font-mono text-xs text-slate-200">
          {events.length === 0 && <li className="text-slate-500">En attente du premier événement…</li>}
          {events.map((e) => (
            <li key={e.seq}>
              <span className="text-slate-500">{new Date(e.ts * 1000).toLocaleTimeString()}</span>{' '}
              <span className="text-indigo-300">[{e.stage}]</span> {e.message}
            </li>
          ))}
        </ul>
      </div>
    </section>
  )
}
