import { reportUrl } from '../api.js'

/** T3.4 : export du rapport final en JSON, Markdown, ou PDF (impression du navigateur). */
export default function ExportBar({ jobId }) {
  const btn =
    'rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium hover:bg-slate-100'
  return (
    <div className="no-print flex flex-wrap items-center gap-2">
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
  )
}
