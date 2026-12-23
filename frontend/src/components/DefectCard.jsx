import { EVIDENCE, STATUS } from '../status.js'
import DiffView from './DiffView.jsx'

const VERDICT = {
  ACCEPTED: 'Accepté : le test de reproduction passe du rouge au vert, sans régression',
  REJECTED: 'Rejeté : le correctif n\'a pas passé la validation, voir la raison ci-dessous',
  REGRESSION: 'Régression : le correctif casse des tests existants',
  AUDIT_ONLY: 'À revoir : correction non prouvée par un test, voir la raison ci-dessous',
}

const SEVERITY = {
  CRITICAL: 'bg-red-700 text-white',
  HIGH: 'bg-orange-100 text-orange-900 ring-1 ring-inset ring-orange-200',
  MEDIUM: 'bg-yellow-50 text-yellow-900 ring-1 ring-inset ring-yellow-200',
  LOW: 'bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-200',
}

function Badge({ className, children }) {
  return <span className={`badge ${className}`}>{children}</span>
}

function Row({ label, children }) {
  return (
    <div className="grid gap-1 text-sm sm:grid-cols-[9rem_1fr]">
      <dt className="text-[13px] font-medium text-slate-500">{label}</dt>
      <dd className="text-slate-800">{children}</dd>
    </div>
  )
}

function ValidationPanel({ v, hasRepro }) {
  return (
    <div className="space-y-3 rounded-md border border-slate-200 bg-slate-50/60 p-4">
      <h4 className="text-sm font-semibold text-slate-900">Décision de validation</h4>
      <p className="text-sm text-slate-700">{VERDICT[v.verdict] || v.verdict}</p>
      <dl className="grid gap-2 text-sm sm:grid-cols-2">
        <Row label="Test de repro">
          {hasRepro
            ? `avant le patch : ${v.repro_test_before ? 'passe (anormal)' : 'échoue (attendu)'} · après : ${v.repro_test_after ? 'passe' : 'échoue'}`
            : 'aucun'}
        </Row>
        <Row label="Tests existants">
          {v.tests_passed_before} réussis avant, {v.tests_passed_after} après ({v.tests_failed_after} en échec)
        </Row>
        <Row label="Sandbox">
          {v.sandbox_mode}
          {v.sandbox_image ? ` · ${v.sandbox_image}` : ''} · {Number(v.duration_seconds).toFixed(1)} s
        </Row>
      </dl>
      {v.reason && <p className="text-sm text-slate-600">{v.reason}</p>}
      {v.regressed_tests?.length > 0 && (
        <div>
          <p className="text-sm font-medium text-red-700">Tests cassés par le patch</p>
          <ul className="list-inside list-disc text-xs text-red-700">
            {v.regressed_tests.map((t) => (
              <li key={t}>{t}</li>
            ))}
          </ul>
        </div>
      )}
      {v.flaky_tests?.length > 0 && (
        <p className="text-xs text-amber-700">Tests instables (ignorés) : {v.flaky_tests.join(', ')}</p>
      )}
      {v.error_output && (
        <details>
          <summary className="cursor-pointer text-sm font-medium text-slate-700">Logs des tests</summary>
          <pre className="mt-2 max-h-72 overflow-auto rounded-md bg-ink-900 p-3 font-mono text-xs text-slate-200">
            {v.error_output}
          </pre>
        </details>
      )}
    </div>
  )
}

function DecisionBar({ decision, onDecide, disabled }) {
  const current = decision?.decision
  const btn = (kind, label, active, cls) => (
    <button
      type="button"
      disabled={disabled}
      onClick={() => onDecide(current === kind ? 'pending' : kind)}
      className={`rounded-md border px-3 py-1.5 text-sm font-medium disabled:opacity-50 ${
        active ? cls : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50'
      }`}
    >
      {label}
    </button>
  )
  return (
    <div className="no-print flex flex-wrap items-center gap-2 border-t border-slate-100 pt-4">
      <span className="text-sm font-medium text-slate-700">Votre décision :</span>
      {btn('accepted', 'Accepter la correction', current === 'accepted', 'border-emerald-700 bg-emerald-700 text-white')}
      {btn('rejected', 'Rejeter', current === 'rejected', 'border-red-700 bg-red-700 text-white')}
      <span className="text-xs text-slate-500">La fusion reste une décision humaine.</span>
    </div>
  )
}

export default function DefectCard({ outcome, decision, onDecide, deciding }) {
  const { defect: d, analysis: a, status, attempts, final_patch: patch, validation: v, evidence } = outcome
  const ev = evidence?.level ? EVIDENCE[evidence.level] : null
  const st = STATUS[status] || STATUS.SKIPPED
  return (
    <article className="card break-inside-avoid p-5">
      <header className="flex flex-wrap items-center gap-2">
        <h3 className="font-mono text-sm font-semibold text-slate-900">{d.id}</h3>
        <Badge className={st.cls}>{st.label}</Badge>
        {a && <Badge className={SEVERITY[a.severity] || SEVERITY.LOW}>{a.severity}</Badge>}
        {ev && (
          <span title={evidence.label}>
            <Badge className={ev.cls}>{ev.short}</Badge>
          </span>
        )}
        <code className="rounded bg-slate-100 px-2 py-0.5 font-mono text-xs text-slate-700">
          {d.file_path}:{d.line_start}
        </code>
        {d.linter_rule && <Badge className="bg-brand-50 text-brand-700">{d.linter_rule}</Badge>}
        {a?.cwe_id && <Badge className="bg-brand-50 text-brand-700">{a.cwe_id}</Badge>}
      </header>

      <dl className="mt-4 space-y-2">
        <Row label="Défaut">{d.description}</Row>
        {a && <Row label="Cause racine">{a.root_cause}</Row>}
        {a && <Row label="Impact">{a.impact}</Row>}
        {a && <Row label="Priorité">{a.priority} sur 10 (1 = urgent)</Row>}
        <Row label="Confiance">{Math.round(d.confidence * 100)} % à la détection</Row>
        <Row label="Résultat">{outcome.reason}</Row>
      </dl>

      {attempts?.length > 0 && (
        <details className="mt-4">
          <summary className="cursor-pointer text-sm font-medium text-slate-700">
            {attempts.length} itération(s) de réparation
          </summary>
          <ol className="mt-2 space-y-1 text-sm text-slate-600">
            {attempts.map((t) => (
              <li key={t.iteration}>
                <span className="font-medium">#{t.iteration}</span> ({Math.round(t.duration_seconds)} s
                {t.model_used ? `, ${t.model_used}` : ''}) : {t.outcome}
              </li>
            ))}
          </ol>
        </details>
      )}

      {patch && (
        <div className="mt-4 space-y-2">
          <h4 className="text-sm font-semibold text-slate-900">Correctif proposé (avant / après)</h4>
          {patch.explanation && <p className="text-sm text-slate-600">{patch.explanation}</p>}
          <DiffView diff={patch.unified_diff} />
        </div>
      )}

      {v && (
        <div className="mt-4">
          <ValidationPanel v={v} hasRepro={Boolean(patch?.repro_test_code)} />
        </div>
      )}

      {patch && onDecide && (
        <div className="mt-4">
          <DecisionBar decision={decision} onDecide={onDecide} disabled={deciding} />
        </div>
      )}
    </article>
  )
}
