import { useState } from 'react'
import { createPullRequest, errorMessage, patchesUrl, reportUrl } from '../api.js'

/** T3.4 : export du rapport (JSON, Markdown, PDF) + livraison des corrections ACCEPTÉES (.diff, Pull Request). */
export default function ExportBar({ jobId, acceptedCount = 0 }) {
  const [pr, setPr] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const btn = 'btn'
  const off = acceptedCount === 0 ? 'pointer-events-none opacity-50' : ''

  async function openPr() {
    if (!window.confirm(`Créer une Pull Request avec ${acceptedCount} correction(s) acceptée(s) ? La fusion restera manuelle.`)) return
    setBusy(true)
    setError('')
    try {
      setPr(await createPullRequest(jobId))
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="no-print space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm text-slate-500">Exporter le rapport :</span>
        <a className={btn} href={reportUrl(jobId, 'json')} download>
          JSON
        </a>
        <a className={btn} href={reportUrl(jobId, 'md')} download>
          Markdown
        </a>
        <button type="button" className={btn} onClick={() => window.print()}>
          PDF (imprimer)
        </button>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm text-slate-500">Corrections acceptées ({acceptedCount}) :</span>
        <a className={`${btn} ${off}`} href={patchesUrl(jobId)} download aria-disabled={acceptedCount === 0}>
          Télécharger le .diff
        </a>
        <button type="button" className={btn} disabled={acceptedCount === 0 || busy} onClick={openPr}>
          {busy ? 'Création...' : 'Créer la Pull Request'}
        </button>
        {pr && (
          <a className="text-sm font-medium text-emerald-800 underline" href={pr.url} target="_blank" rel="noreferrer">
            Pull Request #{pr.number} créée
          </a>
        )}
      </div>
      {error && (
        <p role="alert" className="alert-error">
          {error}
        </p>
      )}
    </div>
  )
}
