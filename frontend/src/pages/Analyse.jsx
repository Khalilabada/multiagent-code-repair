import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { errorMessage, startAnalysis } from '../api.js'
import Icon from '../components/Icons.jsx'
import { AGENTS } from '../status.js'

const EXAMPLES = ['pallets/click', 'psf/requests']

const GUARANTEES = [
  { icon: 'shield', title: 'Dépôt intact', text: 'Toute correction est faite dans une copie isolée.' },
  { icon: 'flask', title: 'Preuve par les tests', text: 'Test rouge avant, vert après, sans régression.' },
  { icon: 'user', title: 'Décision humaine', text: 'Vous choisissez les défauts et acceptez chaque correctif.' },
]

function Architecture() {
  return (
    <aside className="card p-5" aria-label="Architecture multi-agent">
      <p className="eyebrow">Architecture du pipeline</p>
      <ol className="mt-4">
        {AGENTS.map((a, i) => (
          <li key={a.key} className="relative flex gap-3 pb-4 last:pb-0">
            {i < AGENTS.length - 1 && <span className="absolute left-[15px] top-8 h-[calc(100%-1.5rem)] w-px bg-slate-200" />}
            <span className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-brand-50 text-brand-700 ring-1 ring-inset ring-brand-100">
              <Icon name={a.icon} size={17} />
            </span>
            <div>
              <p className="text-sm font-semibold text-slate-900">{a.name}</p>
              <p className="text-xs leading-5 text-slate-500">{a.role}</p>
            </div>
          </li>
        ))}
      </ol>
      <p className="mt-4 border-t border-slate-100 pt-3 text-xs leading-5 text-slate-500">
        Mémoire : RAG statique (connaissances) et RAG dynamique (corrections validées et refusées). Modèles : routage
        local / cloud selon la complexité.
      </p>
    </aside>
  )
}

const MODES = [
  { modernize: false, title: 'Trouver et réparer des bugs', text: 'Les tests rouges du dépôt d’abord. S’il n’y en a pas, les agents IA cherchent.' },
  { modernize: true, title: 'Moderniser le code', text: 'Règles fixes, sans IA ni quota. Les tests du dépôt vérifient que rien ne casse.' },
]

/** Lancement d'une analyse. L'accueil peut préremplir l'adresse : /analyser?url=... */
export default function Analyse() {
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const [url, setUrl] = useState(params.get('url') || '')
  const [maxDefects, setMaxDefects] = useState(20)
  const [symptom, setSymptom] = useState('')
  const [modernize, setModernize] = useState(false)
  const [validate, setValidate] = useState(true)
  const [review, setReview] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit(e) {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      const { job_id } = await startAnalysis({
        repo_url: url.trim(),
        max_defects: Number(maxDefects),
        validate_patches: validate,
        review_defects: review,
        symptom: modernize ? '' : symptom.trim(),
        modernize,
        failing_tests: validate && !modernize && !symptom.trim(),
      })
      navigate(`/jobs/${job_id}`)
    } catch (err) {
      setError(errorMessage(err))
      setBusy(false)
    }
  }

  return (
    <div className="space-y-8">
      <div className="max-w-3xl">
        <h1 className="page-title">Analyser un dépôt GitHub</h1>
        <p className="mt-2 leading-relaxed text-slate-600">
          Des agents spécialisés détectent les défauts, proposent un correctif et le valident dans une sandbox Docker.
          Une correction n'est déclarée prouvée que si elle passe le processus de validation.
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-[1fr_20rem]">
        <form onSubmit={submit} className="card space-y-5 p-6">
          <div>
            <label htmlFor="repo" className="block text-sm font-medium text-slate-800">
              URL du dépôt
            </label>
            <input
              id="repo"
              type="url"
              required
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://github.com/proprietaire/depot"
              className="input mt-1.5"
            />
            <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-slate-500">
              Exemples
              {EXAMPLES.map((ex) => (
                <button
                  key={ex}
                  type="button"
                  onClick={() => setUrl(`https://github.com/${ex}`)}
                  className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[11px] text-slate-700 hover:bg-slate-100"
                >
                  {ex}
                </button>
              ))}
            </div>
          </div>

          <fieldset>
            <legend className="text-sm font-medium text-slate-800">Que voulez-vous faire ?</legend>
            <div className="mt-2 grid gap-3 sm:grid-cols-2">
              {MODES.map((m) => (
                <label key={m.title} className="flex items-start gap-3 rounded-md border border-slate-200 p-3 text-sm text-slate-700">
                  <input
                    type="radio"
                    name="mode"
                    checked={modernize === m.modernize}
                    onChange={() => setModernize(m.modernize)}
                    className="mt-0.5 h-4 w-4 border-slate-300 text-brand-600"
                  />
                  <span>
                    <strong className="text-slate-900">{m.title}</strong>
                    <span className="block text-xs leading-5 text-slate-500">{m.text}</span>
                  </span>
                </label>
              ))}
            </div>
          </fieldset>

          {!modernize && <div>
            <label htmlFor="symptom" className="block text-sm font-medium text-slate-800">
              Symptôme (facultatif, recommandé)
            </label>
            <textarea
              id="symptom"
              rows={5}
              maxLength={50000}
              value={symptom}
              onChange={(e) => setSymptom(e.target.value)}
              aria-describedby="symptom-help"
              placeholder={'def test_moyenne():\n    assert moyenne([2, 4]) == 3'}
              className="input mt-1.5 font-mono text-xs"
            />
            <p id="symptom-help" className="mt-1 text-xs leading-5 text-slate-500">
              Un test qui échoue, le chemin d&apos;un test du dépôt ou un message d&apos;erreur. Le système cherche alors
              seulement ce défaut, sans pause pour choisir. Vide : tests rouges, puis tout le dépôt.
            </p>
          </div>}

          <div className="grid gap-5 sm:grid-cols-2">
            {!modernize && <div>
              <label htmlFor="max" className="block text-sm font-medium text-slate-800">
                Défauts à traiter
              </label>
              <input
                id="max"
                type="number"
                min="0"
                max="100"
                value={maxDefects}
                onChange={(e) => setMaxDefects(e.target.value)}
                className="input mt-1.5"
              />
              <p className="mt-1 text-xs text-slate-500">0 = tous.</p>
            </div>}
            <label className="flex items-start gap-3 pt-7 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={validate}
                onChange={(e) => setValidate(e.target.checked)}
                className="mt-0.5 h-4 w-4 rounded border-slate-300 text-brand-600"
              />
              Valider chaque correctif dans la sandbox Docker
            </label>
          </div>

          {!modernize && <label className="flex items-start gap-3 rounded-md border border-brand-100 bg-brand-50/60 p-3 text-sm text-slate-700">
            <input
              type="checkbox"
              checked={review}
              onChange={(e) => setReview(e.target.checked)}
              className="mt-0.5 h-4 w-4 rounded border-slate-300 text-brand-600"
            />
            <span>
              <strong className="text-slate-900">Valider les défauts avant la réparation</strong> (recommandé). Vous
              choisissez lesquels traiter et pouvez guider le système. Vous acceptez ou refusez ensuite chaque
              correctif.
            </span>
          </label>}

          {error && (
            <p role="alert" className="alert-error">
              {error}
            </p>
          )}

          <div className="flex flex-wrap items-center gap-4">
            <button type="submit" disabled={busy || !url.trim()} className="btn-primary">
              {busy ? 'Démarrage...' : "Lancer l'analyse"}
              {!busy && <Icon name="arrow" size={16} />}
            </button>
            <p className="text-xs text-slate-500">
              Une analyse complète peut durer plusieurs minutes. Dépôts publics https:// uniquement.
            </p>
          </div>
        </form>

        <Architecture />
      </div>

      <section className="grid gap-4 sm:grid-cols-3" aria-label="Garanties">
        {GUARANTEES.map((g) => (
          <div key={g.title} className="card flex gap-3 p-4">
            <span className="mt-0.5 text-brand-700">
              <Icon name={g.icon} size={20} />
            </span>
            <div>
              <p className="text-sm font-semibold text-slate-900">{g.title}</p>
              <p className="text-xs leading-5 text-slate-500">{g.text}</p>
            </div>
          </div>
        ))}
      </section>
    </div>
  )
}
