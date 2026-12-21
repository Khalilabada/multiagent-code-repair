import Icon from './Icons.jsx'

const STEPS = [
  { key: 'INGESTION', label: 'Analyse du dépôt', agent: 'Repository Analyzer' },
  { key: 'DETECTION', label: 'Détection', agent: 'Detection Agent' },
  { key: 'BASELINE', label: 'Tests d’origine', agent: 'Validation Agent' },
  { key: 'REPAIR', label: 'Réparation', agent: 'Analysis · Repair · Validation' },
  { key: 'REPORT', label: 'Rapport', agent: 'Orchestrator' },
]

function stepState(index, stage, finished, failed) {
  if (finished) return failed && STEPS[index].key === stage ? 'failed' : 'done'
  const current = STEPS.findIndex((s) => s.key === stage)
  if (current === -1) return 'todo'
  if (index < current) return 'done'
  return index === current ? 'active' : 'todo'
}

const DOT = {
  done: 'bg-emerald-600 text-white',
  active: 'bg-brand-600 text-white ring-4 ring-brand-100',
  failed: 'bg-red-600 text-white',
  todo: 'bg-slate-200 text-slate-500',
}

/** Étapes du pipeline, barre de progression et journal des événements en direct. */
export default function ProgressTracker({ stage, progress, events, finished, failed }) {
  return (
    <section className="card p-6" aria-label="Progression du pipeline">
      <ol className="grid gap-5 sm:grid-cols-5">
        {STEPS.map((s, i) => {
          const state = stepState(i, stage, finished, failed)
          return (
            <li key={s.key} className="relative flex items-start gap-3">
              <span
                className={`mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-semibold ${DOT[state]}`}
              >
                {state === 'done' ? (
                  <Icon name="check" size={15} />
                ) : state === 'failed' ? (
                  <Icon name="x" size={15} />
                ) : (
                  i + 1
                )}
              </span>
              <div>
                <p className={`text-sm font-medium ${state === 'todo' ? 'text-slate-400' : 'text-slate-900'}`}>
                  {s.label}
                </p>
                <p className="text-xs text-slate-500">{s.agent}</p>
              </div>
            </li>
          )
        })}
      </ol>

      <div className="mt-6">
        <div className="mb-1.5 flex justify-between text-xs text-slate-500">
          <span>Progression globale</span>
          <span className="font-medium tabular-nums text-slate-700">{progress} %</span>
        </div>
        <div className="h-1.5 overflow-hidden rounded-full bg-slate-100">
          <div
            className={`h-full rounded-full transition-all duration-500 ${failed ? 'bg-red-600' : 'bg-brand-600'}`}
            style={{ width: `${progress}%` }}
          />
        </div>
      </div>

      <div className="mt-6">
        <p className="eyebrow mb-2">Journal des agents</p>
        <ul className="max-h-56 space-y-1 overflow-y-auto rounded-md bg-ink-900 p-3 font-mono text-xs leading-5 text-slate-200">
          {events.length === 0 && <li className="text-slate-500">En attente du premier événement...</li>}
          {events.map((e) => (
            <li key={e.seq}>
              <span className="text-slate-500">{new Date(e.ts * 1000).toLocaleTimeString()}</span>{' '}
              <span className="text-brand-200">[{e.stage}]</span> {e.message}
            </li>
          ))}
        </ul>
      </div>
    </section>
  )
}
