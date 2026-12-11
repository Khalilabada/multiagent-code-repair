import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { errorMessage, startAnalysis } from '../api.js'

const EXAMPLES = ['https://github.com/pallets/click', 'https://github.com/psf/requests']

export default function Home() {
  const navigate = useNavigate()
  const [url, setUrl] = useState('')
  const [maxDefects, setMaxDefects] = useState(10)
  const [validate, setValidate] = useState(true)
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
      })
      navigate(`/jobs/${job_id}`)
    } catch (err) {
      setError(errorMessage(err))
      setBusy(false)
    }
  }

  return (
    <div className="mx-auto max-w-2xl">
      <h1 className="text-3xl font-bold tracking-tight text-slate-900">Analyser un dépôt GitHub</h1>
      <p className="mt-2 text-slate-600">
        Les agents détectent les défauts, proposent un correctif et le valident dans une sandbox Docker. Le dépôt
        d'origine n'est jamais modifié.
      </p>

      <form onSubmit={submit} className="mt-8 space-y-5 rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div>
          <label htmlFor="repo" className="block text-sm font-medium text-slate-700">
            URL du dépôt (https)
          </label>
          <input
            id="repo"
            type="url"
            required
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://github.com/proprietaire/depot"
            className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-200"
          />
          <div className="mt-2 flex flex-wrap gap-2 text-xs text-slate-500">
            Exemples :
            {EXAMPLES.map((ex) => (
              <button
                key={ex}
                type="button"
                onClick={() => setUrl(ex)}
                className="rounded bg-slate-100 px-2 py-0.5 hover:bg-slate-200"
              >
                {ex.replace('https://github.com/', '')}
              </button>
            ))}
          </div>
        </div>

        <div className="grid gap-5 sm:grid-cols-2">
          <div>
            <label htmlFor="max" className="block text-sm font-medium text-slate-700">
              Défauts à traiter (0 = tous)
            </label>
            <input
              id="max"
              type="number"
              min="0"
              max="100"
              value={maxDefects}
              onChange={(e) => setMaxDefects(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-200"
            />
          </div>
          <label className="flex items-center gap-3 pt-6 text-sm text-slate-700">
            <input
              type="checkbox"
              checked={validate}
              onChange={(e) => setValidate(e.target.checked)}
              className="h-4 w-4 rounded border-slate-300 text-indigo-600"
            />
            Valider chaque patch en sandbox Docker
          </label>
        </div>

        {error && (
          <p role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">
            {error}
          </p>
        )}

        <button
          type="submit"
          disabled={busy || !url.trim()}
          className="w-full rounded-lg bg-indigo-600 px-4 py-2.5 font-medium text-white transition hover:bg-indigo-700 disabled:cursor-not-allowed disabled:bg-slate-300"
        >
          {busy ? 'Démarrage…' : "Lancer l'analyse"}
        </button>
        <p className="text-xs text-slate-500">
          Une analyse complète peut durer plusieurs minutes. Seuls les dépôts publics https:// (GitHub, GitLab) sont
          acceptés.
        </p>
      </form>
    </div>
  )
}
