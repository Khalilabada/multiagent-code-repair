import { useState } from 'react'
import { errorMessage, submitSelection } from '../api.js'

const SEVERITY_HINT = 'Indication facultative : où regarder, comportement attendu...'
// Au-delà, prévenir du temps : cas réel (click) 17 défauts cochés, 25 min, 8 jamais traités
const MANY_DEFECTS = 6   // = présélection par défaut (2 lots de 3 réparations parallèles)
// Même règle que triage_tier côté serveur : bruit, style et avertissements non confirmés sont rangés à part.
// Cas réel (Jarvis, 230 alertes) : 13 des 16 défauts cochés étaient du bruit ou du style, 94 % du temps, 0 correction prouvée.
const isLikelyBug = (c) =>
  c.triage_verdict !== 'NOISE' &&
  c.triage_class !== 'hygiene' &&
  (c.triage_class !== 'audit' || c.triage_verdict === 'REAL')

/**
 * Point de contrôle humain (human-in-the-loop) : les défauts sont détectés, MAIS rien n'est réparé
 * tant que vous n'avez pas choisi lesquels traiter. Vous pouvez guider le système avec une indication.
 */
export default function ReviewPanel({ jobId, candidates, timeoutSeconds, onDone }) {
  const [chosen, setChosen] = useState(() => new Set(candidates.filter((c) => c.preselected).map((c) => c.id)))
  const [hints, setHints] = useState({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const toggle = (id) =>
    setChosen((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })

  const bugs = candidates.filter(isLikelyBug)
  const others = candidates.filter((c) => !isLikelyBug(c))
  const chosenOthers = others.filter((c) => chosen.has(c.id)).length

  async function send() {
    setBusy(true)
    setError('')
    try {
      await submitSelection(
        jobId,
        [...chosen].map((id) => ({ defect_id: id, hint: hints[id] || '' })),
      )
      onDone()
    } catch (err) {
      setError(errorMessage(err))
      setBusy(false)
    }
  }

  const renderDefect = (c) => (
    <li key={c.id} className="rounded-md border border-slate-200 bg-white p-3">
      <label className="flex cursor-pointer items-start gap-3">
        <input
          type="checkbox"
          checked={chosen.has(c.id)}
          onChange={() => toggle(c.id)}
          className="mt-1 h-4 w-4 rounded border-slate-300 text-brand-600"
        />
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-2 text-sm">
            <strong>{c.id}</strong>
            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs">{c.defect_type}</span>
            <span className="font-mono text-xs text-slate-500">
              {c.file_path}:{c.line_start}
            </span>
            <span className="text-xs text-slate-500">confiance {Math.round(c.confidence * 100)} %</span>
            {c.related_tests > 0 && (
              <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-xs text-emerald-800 ring-1 ring-inset ring-emerald-200">
                couvert par {c.related_tests} fichier(s) de test
              </span>
            )}
            {c.related_tests === 0 && (
              <span
                className="rounded bg-slate-200 px-1.5 py-0.5 text-xs text-slate-700"
                title="Aucun test existant n'importe ce module : la preuve de la correction sera plus difficile"
              >
                aucun test lié
              </span>
            )}
            {c.triage_verdict === 'REAL' && (
              <span className="rounded bg-emerald-700 px-1.5 py-0.5 text-xs text-white" title={c.triage_reason || ''}>
                {c.linter_rule?.startsWith('OSV:') ? 'vulnérabilité publiée' : "bug confirmé par l'IA"}
              </span>
            )}
            {c.triage_verdict === 'NOISE' && (
              <span className="rounded bg-slate-200 px-1.5 py-0.5 text-xs text-slate-700" title={c.triage_reason || ''}>
                bruit probable
              </span>
            )}
            {c.triage_class === 'audit' && (
              <span
                className="rounded bg-amber-100 px-1.5 py-0.5 text-xs text-amber-800"
                title="Avertissement de sécurité à examiner : aucun changement de code ne le fait disparaître"
              >
                à auditer
              </span>
            )}
            {c.triage_class === 'hygiene' && (
              <span className="rounded bg-amber-100 px-1.5 py-0.5 text-xs text-amber-800" title="Style ou propreté : rarement un vrai bug">
                hygiène
              </span>
            )}
          </span>
<span className="mt-1 block text-sm text-slate-700">{c.description}</span>
          {c.triage_reason && <span className="mt-1 block text-xs text-slate-600">{c.linter_rule?.startsWith('OSV:') ? 'Source' : "Avis de l'IA"} : {c.triage_reason}</span>}
          {c.code_snippet && (
            <pre className="mt-2 overflow-x-auto rounded bg-ink-900 p-2 font-mono text-xs text-slate-100">{c.code_snippet}</pre>
          )}
        </span>
      </label>
      {chosen.has(c.id) && (
        <input
          type="text"
          maxLength={500}
          value={hints[c.id] || ''}
          onChange={(e) => setHints((h) => ({ ...h, [c.id]: e.target.value }))}
          placeholder={SEVERITY_HINT}
          aria-label={`Indication pour ${c.id}`}
          className="input mt-2"
        />
      )}
    </li>
  )

  return (
    <section className="no-print rounded-lg border border-brand-200 bg-brand-50/50 p-5 shadow-card" aria-label="Validation humaine">
      <p className="eyebrow text-brand-700">Point de contrôle humain</p>
      <h2 className="mt-1 text-lg font-semibold">Votre validation avant réparation</h2>
      <p className="mt-1 text-sm text-slate-600">
        {candidates.length} défaut(s) détecté(s). Cochez ceux à réparer : les autres seront ignorés (gain de temps et
        de quota LLM). Ajoutez une indication si vous savez où est le problème.
        {timeoutSeconds ? ` Sans réponse sous ${Math.round(timeoutSeconds / 60)} min, la présélection est appliquée.` : ''}
      </p>

      <h3 className="mt-4 text-sm font-semibold">Bugs probables ({bugs.length}) : à réparer en priorité</h3>
      {bugs.length ? (
        <ul className="mt-2 space-y-3">{bugs.map(renderDefect)}</ul>
      ) : (
        <p className="mt-2 text-sm text-slate-600">Aucun bug probable trouvé dans ce dépôt.</p>
      )}

      {others.length > 0 && (
        <details className="mt-4">
          <summary className="cursor-pointer text-sm font-semibold">
            Bruit, style et avertissements ({others.length}) : réparation déconseillée
          </summary>
          <p className="mt-2 text-sm text-slate-600">
            L&apos;IA juge que ce ne sont probablement pas des bugs. Les réparer prend du temps et du quota, et la
            correction ne peut presque jamais être prouvée par un test.
          </p>
          <ul className="mt-2 space-y-3">{others.map(renderDefect)}</ul>
        </details>
      )}

      {chosenOthers > 0 && (
        <p className="mt-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          {chosenOthers} défaut(s) coché(s) sont du bruit, du style ou de simples avertissements : ils ralentiront
          l&apos;analyse.
        </p>
      )}

      {chosen.size > MANY_DEFECTS && (
        <p className="mt-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
          {chosen.size} défauts cochés : chaque défaut est réparé puis testé séparément. D'après les analyses mesurées,
          comptez de 20 s à 2 min 30 par défaut selon le dépôt. Au-delà du budget de temps, les derniers ne seront pas
          traités.
        </p>
      )}

      {error && (
        <p role="alert" className="alert-error mt-3">
          {error}
        </p>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-3">
        <button
          type="button"
          disabled={busy}
          onClick={send}
          className="btn-primary"
        >
          {busy ? 'Envoi...' : chosen.size ? `Réparer ${chosen.size} défaut(s)` : 'Ne rien réparer et terminer'}
        </button>
        <button
          type="button"
          onClick={() => setChosen(new Set(bugs.map((c) => c.id)))}
          className="text-sm text-brand-700 underline"
        >
          Cocher tous les bugs probables
        </button>
        <button type="button" onClick={() => setChosen(new Set())} className="text-sm text-brand-700 underline">
          Tout décocher
        </button>
      </div>
    </section>
  )
}
