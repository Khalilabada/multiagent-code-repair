import { useMemo, useState } from 'react'
import { STATUS } from '../status.js'
import DefectCard from './DefectCard.jsx'
import ExportBar from './ExportBar.jsx'

const PIPELINE = {
  COMPLETED: { label: 'Terminé', cls: 'bg-emerald-100 text-emerald-800' },
  PARTIAL: { label: 'Partiel', cls: 'bg-amber-100 text-amber-800' },
  REJECTED: { label: 'Dépôt refusé', cls: 'bg-red-100 text-red-800' },
  FAILED: { label: 'Échec', cls: 'bg-red-100 text-red-800' },
}

function Stat({ label, value, tone = 'text-slate-900' }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <p className="text-xs uppercase tracking-wide text-slate-500">{label}</p>
      <p className={`mt-1 text-2xl font-bold ${tone}`}>{value}</p>
    </div>
  )
}

/** T3.3 : synthèse de l'analyse, liste filtrable des défauts, diffs et décisions de validation. */
export default function Dashboard({ jobId, report }) {
  const [filter, setFilter] = useState('ALL')
  const counts = useMemo(() => {
    const c = { FIXED: 0, AUDIT_ONLY: 0, FAILED: 0, SKIPPED: 0 }
    report.outcomes.forEach((o) => {
      c[o.status] = (c[o.status] || 0) + 1
    })
    return c
  }, [report])
  const shown = report.outcomes.filter((o) => filter === 'ALL' || o.status === filter)
  const pipeline = PIPELINE[report.status] || PIPELINE.FAILED

  return (
    <div className="space-y-6">
      <section className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <span className={`rounded-full px-3 py-1 text-sm font-medium ${pipeline.cls}`}>{pipeline.label}</span>
          <p className="text-sm text-slate-600">{report.message}</p>
        </div>
        <ExportBar jobId={jobId} />
      </section>

      <section className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="Défauts détectés" value={report.defects_detected} />
        <Stat label="Corrigés et prouvés" value={counts.FIXED} tone="text-emerald-600" />
        <Stat label="À revoir" value={counts.AUDIT_ONLY} tone="text-amber-600" />
        <Stat label="Échecs" value={counts.FAILED + counts.SKIPPED} tone="text-red-600" />
        <Stat label="Durée" value={`${Math.round(report.duration_seconds)} s`} />
      </section>

      <section className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-600 shadow-sm">
        <p>
          <span className="font-medium text-slate-800">Dépôt :</span> {report.repo_url}
          {report.commit_hash && ` @ ${report.commit_hash.slice(0, 10)}`} · {report.language || 'langage inconnu'}
        </p>
        {report.baseline_passed != null && (
          <p>
            <span className="font-medium text-slate-800">Tests d'origine :</span> {report.baseline_passed} réussis,{' '}
            {report.baseline_failed} en échec
          </p>
        )}
        {report.python_info && (
          <p>
            <span className="font-medium text-slate-800">Sandbox :</span> {report.python_info}
          </p>
        )}
      </section>

      {report.errors?.length > 0 && (
        <section className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
          <p className="font-medium">Incidents pendant l'analyse</p>
          <ul className="mt-1 list-inside list-disc">
            {report.errors.map((e, i) => (
              <li key={i}>{e.split('\n')[0]}</li>
            ))}
          </ul>
        </section>
      )}

      <section className="space-y-4">
        <div className="no-print flex flex-wrap items-center gap-2">
          <h2 className="mr-2 text-lg font-semibold text-slate-900">Défauts</h2>
          {['ALL', 'FIXED', 'AUDIT_ONLY', 'FAILED', 'SKIPPED'].map((k) => (
            <button
              key={k}
              type="button"
              onClick={() => setFilter(k)}
              className={`rounded-full px-3 py-1 text-xs font-medium ${
                filter === k ? 'bg-slate-900 text-white' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
              }`}
            >
              {k === 'ALL' ? `Tous (${report.outcomes.length})` : `${STATUS[k].label} (${counts[k] || 0})`}
            </button>
          ))}
        </div>
        {shown.length === 0 && (
          <p className="rounded-lg bg-slate-100 px-4 py-6 text-center text-sm text-slate-500">
            Aucun défaut à afficher pour ce filtre.
          </p>
        )}
        {shown.map((o) => (
          <DefectCard key={o.defect.id} outcome={o} />
        ))}
      </section>
    </div>
  )
}
