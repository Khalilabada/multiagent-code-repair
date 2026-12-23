import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { errorMessage, listJobs } from '../api.js'
import Icon from '../components/Icons.jsx'
import { OUTCOME_BAR, STATUS, repoName } from '../status.js'

const LIVE = ['queued', 'running', 'awaiting_review']
const total = (o) => Object.values(o || {}).reduce((a, b) => a + b, 0)

/** Barre de bilan : une portion par état, avec le même code couleur que la sculpture. */
function OutcomeBar({ outcomes, className = 'h-3' }) {
  const n = total(outcomes)
  if (!n) return <div className={`rounded-sm bg-slate-100 ${className}`} />
  const label = OUTCOME_BAR.filter(([k]) => outcomes[k]).map(([k]) => `${outcomes[k]} ${STATUS[k].label}`).join(', ')
  return (
    <div role="img" aria-label={label} title={label} className={`flex gap-0.5 overflow-hidden rounded-sm ${className}`}>
      {OUTCOME_BAR.filter(([k]) => outcomes[k]).map(([k, bg]) => (
        <span key={k} className={bg} style={{ flexGrow: outcomes[k] }} />
      ))}
    </div>
  )
}

export default function Overview() {
  const [jobs, setJobs] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let alive = true
    const load = () => listJobs().then((j) => { if (alive) { setJobs(j); setError('') } })
      .catch((e) => alive && setError(errorMessage(e)))
    load()
    const timer = setInterval(load, 10000)
    return () => { alive = false; clearInterval(timer) }
  }, [])

  const all = jobs || []
  const live = all.filter((j) => LIVE.includes(j.status))
  const treated = all.filter((j) => total(j.outcomes) > 0)
  const sum = {}
  treated.forEach((j) => Object.entries(j.outcomes).forEach(([k, v]) => { sum[k] = (sum[k] || 0) + v }))

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="page-title">Tableau de bord</h1>
          <p className="mt-1 text-slate-600">L'ensemble des analyses faites sur ce serveur.</p>
        </div>
        <Link to="/analyser" className="btn-primary">Nouvelle analyse</Link>
      </div>
      {error && <p role="alert" className="alert-error">{error}</p>}
      {!jobs && !error && <p className="text-sm text-slate-500">Chargement...</p>}

      {live.map((j) => (
        <Link key={j.job_id} to={`/jobs/${j.job_id}`} className="card flex flex-wrap items-center justify-between gap-3 border-brand-200 bg-brand-50 p-4">
          <span>
            <span className="font-semibold text-slate-900">{repoName(j.repo_url)}</span>
            <span className="block text-sm text-slate-600">{j.awaiting_review ? 'Votre choix est attendu avant la réparation.' : j.message}</span>
          </span>
          <span className="btn">{j.awaiting_review ? 'Choisir les défauts' : `Suivre (${j.progress} %)`}</span>
        </Link>
      ))}

      {jobs && all.length === 0 && (
        <div className="card p-10 text-center">
          <p className="font-semibold">Aucune analyse pour le moment</p>
          <p className="mt-1 text-sm text-slate-600">Collez l'adresse d'un dépôt Python public pour lancer la première.</p>
        </div>
      )}

      {treated.length > 0 && (
        <>
          <section className="card p-6">
            <h2 className="text-lg font-semibold">
              {total(sum)} défauts traités sur {treated.length} analyses
            </h2>
            <OutcomeBar outcomes={sum} className="mt-5 h-8" />
            <dl className="mt-5 grid grid-cols-2 gap-5 sm:grid-cols-4">
              {OUTCOME_BAR.map(([k, bg]) => (
                <div key={k}>
                  <dt className="flex items-center gap-2 text-sm text-slate-600">
                    <span className={`h-2.5 w-4 rounded-sm ${bg}`} />
                    {STATUS[k].label}
                  </dt>
                  <dd className="mt-1 text-3xl font-semibold tabular-nums">{sum[k] || 0}</dd>
                </div>
              ))}
            </dl>
          </section>

          <section className="card overflow-hidden">
            <div className="flex items-center justify-between px-6 py-4">
              <h2 className="text-lg font-semibold">Dernières analyses</h2>
              <Link to="/history" className="text-sm font-medium text-brand-700 underline">Tout l'historique</Link>
            </div>
            <ul className="divide-y divide-slate-100 border-t border-slate-200">
              {treated.slice(0, 8).map((j) => (
                <li key={j.job_id}>
                  <Link to={`/jobs/${j.job_id}`} className="grid items-center gap-x-6 gap-y-2 px-6 py-3.5 hover:bg-slate-50 sm:grid-cols-[1.2fr_1.5fr_auto]">
                    <span className="min-w-0">
                      <span className="block truncate font-medium text-slate-900">{repoName(j.repo_url)}</span>
                      <span className="text-xs text-slate-500">
                        {new Date(j.created_at * 1000).toLocaleDateString('fr-FR', { dateStyle: 'medium' })}, {j.defects_detected} signalements
                      </span>
                    </span>
                    <OutcomeBar outcomes={j.outcomes} />
                    <Icon name="arrow" size={16} className="hidden text-slate-400 sm:block" />
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
    </div>
  )
}
