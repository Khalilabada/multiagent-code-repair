import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { errorMessage, eventsUrl, getResults, getStatus } from '../api.js'
import Dashboard from '../components/Dashboard.jsx'
import ProgressTracker from '../components/ProgressTracker.jsx'

/** Suivi en direct d'une analyse (SSE), puis affichage du tableau de bord des résultats. */
/** key={jobId} : l'état est réinitialisé par remontage quand on change d'analyse. */
export default function JobPage() {
  const { jobId } = useParams()
  return <Job key={jobId} jobId={jobId} />
}

function Job({ jobId }) {
  const [status, setStatus] = useState(null)
  const [events, setEvents] = useState([])
  const [report, setReport] = useState(null)
  const [error, setError] = useState('')
  const seen = useRef(new Set())

  useEffect(() => {
    let source
    let cancelled = false
    seen.current = new Set()

    async function finish() {
      try {
        const s = await getStatus(jobId)
        if (cancelled) return
        setStatus(s)
        if (s.status === 'completed') setReport(await getResults(jobId))
        else if (s.status === 'failed') setError(s.error || "L'analyse a échoué")
      } catch (err) {
        if (!cancelled) setError(errorMessage(err))
      }
    }

    async function start() {
      try {
        setStatus(await getStatus(jobId))
      } catch (err) {
        if (!cancelled) setError(errorMessage(err))
        return
      }
      source = new EventSource(eventsUrl(jobId))
      source.addEventListener('progress', (msg) => {
        const ev = JSON.parse(msg.data)
        if (seen.current.has(ev.seq)) return // le navigateur rejoue les événements après une reconnexion
        seen.current.add(ev.seq)
        setEvents((prev) => [...prev, ev])
        setStatus((prev) => ({ ...(prev || {}), stage: ev.stage, progress: ev.progress, message: ev.message }))
      })
      source.addEventListener('end', () => {
        source.close()
        finish()
      })
    }

    start()
    return () => {
      cancelled = true
      source?.close()
    }
  }, [jobId])

  const finished = status?.status === 'completed' || status?.status === 'failed' || Boolean(report)
  const failed = status?.status === 'failed'

  return (
    <div className="space-y-6">
      <div className="no-print flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">Analyse {jobId}</h1>
          {status?.repo_url && <p className="text-sm text-slate-500">{status.repo_url}</p>}
        </div>
        <Link to="/" className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-100">
          Nouvelle analyse
        </Link>
      </div>

      {error && (
        <p role="alert" className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-700">
          {error}
        </p>
      )}

      {!report && (
        <ProgressTracker
          stage={status?.stage}
          progress={status?.progress ?? 0}
          events={events}
          finished={finished}
          failed={failed}
        />
      )}

      {report && <Dashboard jobId={jobId} report={report} />}
    </div>
  )
}
