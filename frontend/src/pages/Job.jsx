import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { cancelJob, errorMessage, eventsUrl, getCandidates, getResults, getStatus } from '../api.js'
import Dashboard from '../components/Dashboard.jsx'
import ProgressTracker from '../components/ProgressTracker.jsx'
import ReviewPanel from '../components/ReviewPanel.jsx'
import Sculpture from '../components/Sculpture.jsx'
import { repoName } from '../status.js'

// Étape réelle du pipeline -> étape montrée par la sculpture
const PHASE = { INGESTION: 0, DETECTION: 1, BASELINE: 1, REPAIR: 2, REPORT: 3, DONE: 3 }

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
  const [review, setReview] = useState(null) // { candidates, timeout_seconds } quand l'humain doit choisir
  const seen = useRef(new Set())

  /** Affiche l'état final : appelé par la fin du flux SSE, ou par l'interrogation si le flux est coupé. */
  const finish = useCallback(async () => {
    try {
      const s = await getStatus(jobId)
      if (s.status === 'completed') setReport(await getResults(jobId))
      else if (s.status === 'failed') setError(s.error || "L'analyse a échoué")
      else if (s.status === 'cancelled') setError(s.error || 'Analyse annulée')
      setStatus(s)
    } catch (err) {
      setError(errorMessage(err))
    }
  }, [jobId])

  useEffect(() => {
    let source
    let cancelled = false
    seen.current = new Set()

    async function start() {
      try {
        setStatus(await getStatus(jobId))
      } catch (err) {
        if (!cancelled) setError(errorMessage(err))
        return
      }
      if (cancelled) return // page quittée pendant la requête : ne pas laisser un flux ouvert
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
  }, [jobId, finish])

  const finished =
    ['completed', 'failed', 'cancelled'].includes(status?.status) || Boolean(report)

  // Détecte la pause « validation humaine » (le flux SSE ne change pas le statut du job)
  useEffect(() => {
    if (finished) return undefined
    let stop = false
    const timer = setInterval(async () => {
      try {
        const s = await getStatus(jobId)
        if (stop) return
        if (['completed', 'failed', 'cancelled'].includes(s.status)) {
          await finish() // flux SSE coupé (serveur redémarré) : la page restait bloquée sur « en cours »
        } else if (s.status === 'awaiting_review') {
          const data = await getCandidates(jobId)
          if (!stop && data.awaiting_review) setReview((prev) => prev || data)
        } else {
          setReview(null)
        }
      } catch {
        /* le suivi SSE reste la source principale ; on réessaie au prochain tick */
      }
    }, 2000)
    return () => {
      stop = true
      clearInterval(timer)
    }
  }, [jobId, finished, finish])
  const [cancelling, setCancelling] = useState(false)

  async function onCancel() {
    if (!window.confirm("Annuler l'analyse ? Les résultats déjà obtenus seront conservés dans un rapport partiel.")) return
    setCancelling(true)
    try {
      await cancelJob(jobId)
    } catch (err) {
      setError(errorMessage(err))
      setCancelling(false)
    }
  }
  const failed = status?.status === 'failed'

  return (
    <div className="space-y-6">
      <div className="no-print flex items-center justify-between">
        <div>
          <p className="eyebrow">Analyse <span className="font-mono normal-case tracking-normal">{jobId}</span></p>
          <h1 className="mt-1 page-title">
            {repoName(status?.repo_url) || 'Analyse en cours'}
          </h1>
          {status?.repo_url && <p className="font-mono text-xs text-slate-500">{status.repo_url}</p>}
        </div>
        <Link to="/analyser" className="btn">
          Nouvelle analyse
        </Link>
      </div>

      {error && (
        <p role="alert" className="alert-error">
          {error}
        </p>
      )}

      {!finished && (
        <div className="no-print">
          <button
            type="button"
            disabled={cancelling}
            onClick={onCancel}
            className="btn border-red-300 text-red-700 hover:bg-red-50"
          >
            {cancelling ? 'Annulation en cours...' : "Annuler l'analyse"}
          </button>
        </div>
      )}

      {review && !finished && (
        <ReviewPanel
          key={review.candidates.map((c) => c.id).join()}
          jobId={jobId}
          candidates={review.candidates}
          timeoutSeconds={review.timeout_seconds}
          onDone={() => setReview(null)}
        />
      )}

      {!report && !finished && (
        <div className="no-print h-64 overflow-hidden rounded-xl border border-slate-200 bg-slate-200/60 sm:h-80">
          <Sculpture phase={PHASE[status?.stage] ?? 0} frame={[0, 0, 0.72]} />
        </div>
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
