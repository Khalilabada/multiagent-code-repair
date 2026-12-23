import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { errorMessage, listJobs } from '../api.js'
import Icon from '../components/Icons.jsx'
import { repoName } from '../status.js'

const STATE = {
  completed: { label: 'Terminée', cls: 'bg-emerald-50 text-emerald-800 ring-1 ring-inset ring-emerald-200' },
  running: { label: 'En cours', cls: 'bg-brand-50 text-brand-700 ring-1 ring-inset ring-brand-200' },
  queued: { label: 'En attente', cls: 'bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-200' },
  awaiting_review: { label: 'Validation requise', cls: 'bg-amber-50 text-amber-800 ring-1 ring-inset ring-amber-200' },
  failed: { label: 'Échec', cls: 'bg-red-50 text-red-800 ring-1 ring-inset ring-red-200' },
  rejected: { label: 'Dépôt refusé', cls: 'bg-red-50 text-red-800 ring-1 ring-inset ring-red-200' },
  cancelled: { label: 'Annulée', cls: 'bg-slate-100 text-slate-700 ring-1 ring-inset ring-slate-200' },
}

const ACTIVE = ['queued', 'running', 'awaiting_review']

const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString('fr-FR', { dateStyle: 'medium', timeStyle: 'short' }) : '')
function duration(j) {
  if (!j.started_at || !j.finished_at) return ''
  const s = Math.round(j.finished_at - j.started_at)
  return s >= 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s} s`
}

/** Historique des analyses conservées par le serveur (jobs_data). */
export default function History() {
  const [jobs, setJobs] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let alive = true
    let timer
    const load = () =>
      listJobs()
        .then((j) => {
          if (!alive) return
          setJobs(j)
          setError('')
          if (j.some((x) => ACTIVE.includes(x.status))) timer = setTimeout(load, 3000)
        })
        .catch((e) => alive && setError(errorMessage(e)))
    load()
    return () => {
      alive = false
      clearTimeout(timer)
    }
  }, [])

  return (
    <div className="space-y-6">
      <div>
        <p className="eyebrow">Traçabilité</p>
        <h1 className="mt-1 page-title">Historique des analyses</h1>
        <p className="mt-1 text-sm text-slate-600">
          Chaque analyse conserve son rapport, ses décisions et ses correctifs, même après un redémarrage du serveur.
        </p>
      </div>

      {error && (
        <p role="alert" className="alert-error">
          {error}
        </p>
      )}
      {!jobs && !error && <p className="text-sm text-slate-500">Chargement...</p>}
      {jobs && jobs.length === 0 && (
        <div className="card p-8 text-center text-sm text-slate-500">
          Aucune analyse pour le moment.{' '}
          <Link to="/analyser" className="font-medium text-brand-700 underline">
            Lancer la première
          </Link>
        </div>
      )}

      {jobs && jobs.length > 0 && (
        <div className="card overflow-x-auto">
          <table className="w-full min-w-[40rem] text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-3 font-semibold">Dépôt</th>
                <th className="px-4 py-3 font-semibold">Statut</th>
                <th className="px-4 py-3 font-semibold">Bilan</th>
                <th className="px-4 py-3 font-semibold">Date</th>
                <th className="px-4 py-3 font-semibold">Durée</th>
                <th className="px-4 py-3" />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {jobs.map((j) => {
                // Un job « terminé » dont le pipeline a refusé le dépôt ou échoué n'est pas un succès
                const key =
                  j.status === 'completed' && j.pipeline_status === 'REJECTED'
                    ? 'rejected'
                    : j.status === 'completed' && j.pipeline_status === 'FAILED'
                      ? 'failed'
                      : j.status
                // Annulée en cours de route : le serveur garde un rapport partiel et la compte comme terminée
                const st = j.message?.startsWith('Analyse annulée') ? STATE.cancelled : STATE[key] || STATE.queued
                return (
                  <tr key={j.job_id} className="hover:bg-slate-50">
                    <td className="px-4 py-3">
                      <p className="font-medium text-slate-900">{repoName(j.repo_url)}</p>
                      <p className="font-mono text-xs text-slate-500">{j.job_id}</p>
                    </td>
                    <td className="px-4 py-3">
                      <span className={`badge ${st.cls}`}>{st.label}</span>
                    </td>
                    <td className="max-w-xs px-4 py-3 text-xs leading-5 text-slate-600">
                      {j.defects_detected != null && (
                        <span className="font-medium text-slate-800">{j.defects_detected} détecté(s). </span>
                      )}
                      {j.message}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-slate-600">{when(j.created_at)}</td>
                    <td className="whitespace-nowrap px-4 py-3 text-slate-600">{duration(j)}</td>
                    <td className="px-4 py-3 text-right">
                      <Link to={`/jobs/${j.job_id}`} className="btn">
                        Ouvrir
                        <Icon name="arrow" size={14} />
                      </Link>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
