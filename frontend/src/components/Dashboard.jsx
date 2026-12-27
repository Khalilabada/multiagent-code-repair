import { useMemo, useState } from 'react'
import { errorMessage, setDecision } from '../api.js'
import { OUTCOME_BAR, STATUS } from '../status.js'
import DefectCard from './DefectCard.jsx'
import ExportBar from './ExportBar.jsx'
import Sculpture from './Sculpture.jsx'

const PIPELINE = {
  COMPLETED: { label: 'Terminé', cls: 'bg-emerald-50 text-emerald-800 ring-1 ring-inset ring-emerald-200' },
  PARTIAL: { label: 'Partiel', cls: 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-200' },
  REJECTED: { label: 'Dépôt refusé', cls: 'bg-red-50 text-red-800 ring-1 ring-inset ring-red-200' },
  FAILED: { label: 'Échec', cls: 'bg-red-50 text-red-800 ring-1 ring-inset ring-red-200' },
}

function Stat({ label, value, tone = 'text-slate-900' }) {
  return (
    <div className="card p-4">
      <p className="eyebrow">{label}</p>
      <p className={`mt-1 text-2xl font-semibold tabular-nums ${tone}`}>{value}</p>
    </div>
  )
}

/** T3.3 : synthèse de l'analyse, liste filtrable des défauts, diffs et décisions de validation. */
export default function Dashboard({ jobId, report }) {
  const [filter, setFilter] = useState('ALL')
  const [decisions, setDecisions] = useState(() =>
    Object.fromEntries(report.outcomes.filter((o) => o.decision).map((o) => [o.defect.id, o.decision])),
  )
  const [deciding, setDeciding] = useState(false)
  const [decisionError, setDecisionError] = useState('')
  const acceptedCount = Object.values(decisions).filter((d) => d.decision === 'accepted').length

  async function decide(defectId, decision) {
    setDeciding(true)
    setDecisionError('')
    try {
      const saved = await setDecision(jobId, defectId, decision)
      setDecisions((prev) => ({ ...prev, [defectId]: saved }))
    } catch (err) {
      setDecisionError(errorMessage(err))
    } finally {
      setDeciding(false)
    }
  }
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
          <span className={`badge px-3 py-1 text-sm ${pipeline.cls}`}>{pipeline.label}</span>
          <p className="text-sm text-slate-600">{report.message}</p>
        </div>
        <ExportBar jobId={jobId} acceptedCount={acceptedCount} />
      </section>

      {report.outcomes.length > 0 && (
        <section className="no-print grid items-center overflow-hidden rounded-xl border border-slate-200 bg-slate-200/60 lg:grid-cols-[1fr_20rem]">
          <div className="h-64 sm:h-80">
            <Sculpture statuses={report.outcomes.map((o) => o.status)} frame={[0, 0, 0.72]} />
          </div>
          <div className="p-6">
            <h2 className="text-lg font-semibold">Ce qui dépasse encore</h2>
            <p className="mt-1 text-sm leading-6 text-slate-600">
              Une ligne colorée par défaut traité. Les corrections prouvées ont repris leur place ; le reste attend
              votre décision.
            </p>
            <ul className="mt-4 space-y-1.5 text-sm">
              {OUTCOME_BAR.filter(([k]) => counts[k]).map(([k, bg]) => (
                <li key={k} className="flex items-center gap-2">
                  <span className={`h-2.5 w-6 rounded-sm ${bg}`} />
                  <span className="font-semibold tabular-nums">{counts[k]}</span> {STATUS[k].label.toLowerCase()}
                </li>
              ))}
            </ul>
            {report.outcomes.length > 12 && (
              <p className="mt-3 text-xs text-slate-500">La sculpture montre les 12 premiers défauts.</p>
            )}
          </div>
        </section>
      )}

      <section className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="Défauts détectés" value={report.defects_detected} />
        <Stat label="Corrigés et prouvés" value={counts.FIXED} tone="text-emerald-700" />
        <Stat label="À revoir" value={counts.AUDIT_ONLY} tone="text-amber-700" />
        <Stat label="Échecs" value={counts.FAILED + counts.SKIPPED} tone="text-red-700" />
        <Stat label="Durée" value={`${Math.round(report.duration_seconds)} s`} />
      </section>

      {report.plan?.length > 0 && (
        <section className="card p-5">
          <h2 className="text-lg font-semibold">Plan d'action</h2>
          <p className="mt-1 text-sm text-slate-600">Ce que nous conseillons de faire, dans l'ordre.</p>
          <ol className="mt-4 space-y-4 text-sm leading-6 text-slate-600">
            {report.plan.map((step, i) => (
              <li key={step.title}>
                <p className="font-semibold text-slate-900">
                  {i + 1}. {step.title}
                </p>
                <p>{step.why}</p>
                <ul className="mt-1 list-inside list-disc break-words">
                  {step.items.map((item, j) => (
                    <li key={j}>{item}</li>
                  ))}
                </ul>
              </li>
            ))}
          </ol>
        </section>
      )}

      <section className="card p-4 text-sm leading-6 text-slate-600">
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

      {report.diagnostics?.length > 0 && (
        <section className="rounded-lg border border-slate-300 bg-white p-4 text-sm text-slate-700 shadow-card">
          <p className="eyebrow mb-1">Diagnostic du dépôt</p>
          <ul className="list-inside list-disc space-y-0.5">
            {report.diagnostics.map((d, i) => (
              <li key={i}>{d}</li>
            ))}
          </ul>
        </section>
      )}

      {report.llm_usage?.totals?.calls > 0 && (
        <section className="card p-4 text-sm leading-6 text-slate-600">
          <p className="font-medium text-slate-800">Usage LLM</p>
          <p>
            {report.llm_usage.totals.calls} appel(s) ({report.llm_usage.totals.failed} en échec) ·{' '}
            {report.llm_usage.totals.tokens_in} tokens en entrée, {report.llm_usage.totals.tokens_out} en sortie
            {report.llm_usage.totals.tokens_estimated ? ' (estimés)' : ''} · {report.llm_usage.totals.latency_s} s cumulées
          </p>
          <ul className="mt-1 list-inside list-disc">
            {Object.entries(report.llm_usage.by_task || {}).map(([task, v]) => (
              <li key={task}>
                {task} : {v.calls} appel(s), {v.latency_s} s
              </li>
            ))}
          </ul>
        </section>
      )}

      {report.errors?.length > 0 && (
        <section className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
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
          <h2 className="mr-2 text-lg font-semibold">Défauts</h2>
          {['ALL', 'FIXED', 'AUDIT_ONLY', 'FAILED', 'SKIPPED'].map((k) => (
            <button
              key={k}
              type="button"
              onClick={() => setFilter(k)}
              className={`rounded-md border px-3 py-1 text-xs font-medium ${
                filter === k
                  ? 'border-ink-900 bg-ink-900 text-white'
                  : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50'
              }`}
            >
              {k === 'ALL' ? `Tous (${report.outcomes.length})` : `${STATUS[k].label} (${counts[k] || 0})`}
            </button>
          ))}
        </div>
        {decisionError && (
          <p role="alert" className="alert-error">
            {decisionError}
          </p>
        )}
        {shown.length === 0 && (
          <p className="rounded-lg border border-dashed border-slate-300 px-4 py-6 text-center text-sm text-slate-500">
            Aucun défaut à afficher pour ce filtre.
          </p>
        )}
        {shown.map((o) => (
          <DefectCard
            key={o.defect.id}
            outcome={o}
            decision={decisions[o.defect.id]}
            deciding={deciding}
            onDecide={(decision) => decide(o.defect.id, decision)}
          />
        ))}
      </section>
    </div>
  )
}
