import { STATUS } from '../status.js'
import DiffView from './DiffView.jsx'

const VERDICT = {
  ACCEPTED: 'Accepté : le test de reproduction passe du rouge au vert, sans régression',
  REJECTED: 'Rejeté : le test de reproduction ne valide pas le correctif',
  REGRESSION: 'Régression : le correctif casse des tests existants',
  AUDIT_ONLY: 'Audit seul : validation impossible (environnement de tests défaillant)',
}

const SEVERITY = {
  CRITICAL: 'bg-red-600 text-white',
  HIGH: 'bg-orange-500 text-white',
  MEDIUM: 'bg-yellow-400 text-slate-900',
  LOW: 'bg-slate-300 text-slate-800',
}

function Badge({ className, children }) {
  return <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${className}`}>{children}</span>
}

function Row({ label, children }) {
  return (
    <div className="grid gap-1 text-sm sm:grid-cols-[9rem_1fr]">
      <dt className="font-medium text-slate-500">{label}</dt>
      <dd className="text-slate-800">{children}</dd>
    </div>
  )
}

function ValidationPanel({ v }) {
  return (
    <div className="space-y-3 rounded-lg border border-slate-200 p-4">
      <h4 className="text-sm font-semibold text-slate-900">Décision de validation</h4>
      <p className="text-sm text-slate-700">{VERDICT[v.verdict] || v.verdict}</p>
      <dl className="grid gap-2 text-sm sm:grid-cols-2">
        <Row label="Test de repro">
          avant le patch : {v.repro_test_before ? 'passe (anormal)' : 'échoue (attendu)'} · après :{' '}
          {v.repro_test_after ? 'passe' : 'échoue'}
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
          <pre className="mt-2 max-h-72 overflow-auto rounded-lg bg-slate-900 p-3 text-xs text-slate-200">
            {v.error_output}
          </pre>
        </details>
      )}
    </div>
  )
}

export default function DefectCard({ outcome }) {
  const { defect: d, analysis: a, status, attempts, final_patch: patch, validation: v } = outcome
  const st = STATUS[status] || STATUS.SKIPPED
  return (
    <article className="break-inside-avoid rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <header className="flex flex-wrap items-center gap-2">
        <h3 className="font-semibold text-slate-900">{d.id}</h3>
        <Badge className={st.cls}>{st.label}</Badge>
        {a && <Badge className={SEVERITY[a.severity] || SEVERITY.LOW}>{a.severity}</Badge>}
        <code className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-700">
          {d.file_path}:{d.line_start}
        </code>
        {d.linter_rule && <Badge className="bg-indigo-50 text-indigo-700">{d.linter_rule}</Badge>}
        {a?.cwe_id && <Badge className="bg-indigo-50 text-indigo-700">{a.cwe_id}</Badge>}
      </header>

      <dl className="mt-4 space-y-2">
        <Row label="Défaut">{d.description}</Row>
        {a && <Row label="Cause racine">{a.root_cause}</Row>}
        {a && <Row label="Impact">{a.impact}</Row>}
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
          <ValidationPanel v={v} />
        </div>
      )}
    </article>
  )
}
