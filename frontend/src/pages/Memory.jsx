import { useEffect, useState } from 'react'
import { errorMessage, getMemory, searchMemory } from '../api.js'

const TABS = [
  ['experiences', 'Corrections prouvées', 'Montrées aux agents comme exemples à suivre.'],
  ['rejections', 'Corrections refusées', 'Montrées aux agents comme approches à ne pas reproposer.'],
  ['sheets', 'Fiches de connaissances', 'Défauts connus, écrits à la main avant toute analyse.'],
]
const TRIES = ['argument par défaut mutable', 'requête SQL par concaténation', 'division par zéro sur une liste vide']
const CLOSE = 1.0 // au-delà, la fiche partage peu de sens avec la requête (même seuil que la mémoire dynamique)

function Code({ tone, children }) {
  return <pre className={`overflow-x-auto rounded-md border-l-4 bg-slate-50 p-3 font-mono text-xs leading-5 ${tone}`}>{children}</pre>
}

function Entry({ title, meta, children }) {
  return (
    <details className="group border-b border-slate-200 px-5 py-4 last:border-0">
      <summary className="cursor-pointer">
        <span className="font-medium text-slate-900">{title}</span>
        <span className="mt-0.5 block text-xs text-slate-500">{meta.filter(Boolean).join(', ')}</span>
      </summary>
      <div className="mt-3 space-y-3 text-sm leading-6 text-slate-700">{children}</div>
    </details>
  )
}

function Search() {
  const [q, setQ] = useState('')
  const [found, setFound] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function run(text) {
    setQ(text)
    setBusy(true)
    setError('')
    try {
      setFound(await searchMemory(text))
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="card p-6">
      <h2 className="text-lg font-semibold">Essayer la recherche</h2>
      <p className="mt-1 max-w-2xl text-sm leading-6 text-slate-600">
        Décrivez un défaut. Vous verrez les fiches que les agents recevraient (ils prennent les deux premières). Plus
        la distance est petite, plus la fiche est proche de votre description.
      </p>
      <form className="mt-4 flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); run(q.trim()) }}>
        <input className="input max-w-lg" value={q} onChange={(e) => setQ(e.target.value)} minLength={2} maxLength={500}
          required aria-label="Description du défaut" placeholder="Exemple : fichier ouvert jamais fermé" />
        <button type="submit" className="btn-primary" disabled={busy}>{busy ? 'Recherche...' : 'Chercher'}</button>
      </form>
      <div className="mt-2 flex flex-wrap gap-2">
        {TRIES.map((t) => <button key={t} type="button" className="text-xs text-brand-700 underline" onClick={() => run(t)}>{t}</button>)}
      </div>
      {error && <p role="alert" className="alert-error mt-4">{error}</p>}
      {found && (
        <ol className="mt-5 space-y-3" aria-live="polite">
          {found.map((r) => (
            <li key={r.id} className="grid gap-x-5 gap-y-1 sm:grid-cols-[1fr_16rem] sm:items-center">
              <span className="text-sm">
                <span className="font-medium text-slate-900">{r.title}</span>{' '}
                <span className="font-mono text-xs text-slate-500">{r.id}</span>
              </span>
              <span className="flex items-center gap-3 text-xs text-slate-600">
                <span className="h-2.5 flex-1 rounded-sm bg-slate-100">
                  <span className={`block h-full rounded-sm ${r.distance <= CLOSE ? 'bg-proven' : 'bg-slate-400'}`}
                    style={{ width: `${Math.max(4, 100 - r.distance * 50)}%` }} />
                </span>
                <span className="w-24 tabular-nums">{r.distance.toFixed(2)}, {r.distance <= CLOSE ? 'proche' : 'éloignée'}</span>
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}

export default function Memory() {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [tab, setTab] = useState('experiences')
  useEffect(() => {
    let alive = true
    getMemory().then((d) => alive && setData(d)).catch((e) => alive && setError(errorMessage(e)))
    return () => { alive = false }
  }, [])

  return (
    <div className="space-y-8">
      <div>
        <h1 className="page-title">Mémoire RAG</h1>
        <p className="mt-1 max-w-2xl text-slate-600">
          Ce que les agents consultent avant d'analyser et de corriger. La mémoire aide l'IA ; elle ne remplace jamais
          les tests.
        </p>
      </div>
      <Search />
      {error && <p role="alert" className="alert-error">{error}</p>}
      {!data && !error && <p className="text-sm text-slate-500">Chargement de la mémoire...</p>}
      {data && (
        <section>
          <div className="flex flex-wrap gap-2">
            {TABS.map(([key, label]) => (
              <button key={key} type="button" aria-pressed={tab === key} onClick={() => setTab(key)}
                className={`rounded-md border px-3 py-1.5 text-sm font-medium ${tab === key ? 'border-ink-900 bg-ink-900 text-white' : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50'}`}>
                {label} ({data[key].length})
              </button>
            ))}
          </div>
          <p className="mt-3 text-sm text-slate-600">{TABS.find(([k]) => k === tab)[2]}</p>
          <div className="card mt-3">
            {data[tab].length === 0 && <p className="p-6 text-sm text-slate-500">Rien pour le moment. Cette liste se remplit au fil des analyses.</p>}
            {tab === 'sheets' && data.sheets.map((s) => (
              <Entry key={s.id} title={s.title} meta={[s.id, s.language, s.rule && s.rule !== 'NONE' ? `règle ${s.rule}` : '', s.source]}>
                <Code tone="border-slate-300">{s.content}</Code>
              </Entry>
            ))}
            {tab === 'experiences' && data.experiences.map((e) => (
              <Entry key={e.experience_id} title={e.defect_description} meta={[e.repo, e.file_path, `validée ${e.validation_count} fois`]}>
                <p>{e.root_cause}</p>
                <Code tone="border-found">{e.search_block}</Code>
                <Code tone="border-proven">{e.replace_block}</Code>
              </Entry>
            ))}
            {tab === 'rejections' && data.rejections.map((r) => (
              <Entry key={r.rejection_id} title={r.defect_description} meta={[r.repo, r.file_path]}>
                <p>Motif du refus : {r.reason || 'non précisé'}</p>
                <Code tone="border-pending">{r.replace_block}</Code>
              </Entry>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}
