import { useMemo, useState } from 'react'
import Icon from '../components/Icons.jsx'

/** Construit le workflow GitHub Actions (lignes jointes : évite toute interpolation JS des expressions ${{ }}). */
function buildWorkflow({ maxDefects, gate }) {
  const L = []
  L.push('name: Code Repair')
  L.push('')
  L.push('on:')
  L.push('  pull_request:')
  L.push('    branches: [main]')
  L.push('')
  L.push('permissions:')
  L.push('  contents: read')
  L.push('  pull-requests: write')
  L.push('')
  L.push('jobs:')
  L.push('  analyse:')
  L.push('    runs-on: ubuntu-latest')
  L.push('    timeout-minutes: 40')
  L.push('    env:')
  L.push('      API_URL: ${{ secrets.CODE_REPAIR_API_URL }}')
  L.push('      API_KEY: ${{ secrets.CODE_REPAIR_API_KEY }}')
  L.push('    steps:')
  L.push('      - name: Lancer l\'analyse')
  L.push('        id: start')
  L.push('        run: |')
  L.push('          BODY=\'{"repo_url":"https://github.com/${{ github.repository }}","max_defects":' + maxDefects + ',"review_defects":false}\'')
  L.push('          JOB=$(curl -fsS -X POST "$API_URL/analyze" \\')
  L.push('            -H "Content-Type: application/json" -H "X-API-Key: $API_KEY" -d "$BODY" \\')
  L.push('            | python3 -c "import sys,json; print(json.load(sys.stdin)[\'job_id\'])")')
  L.push('          echo "job=$JOB" >> "$GITHUB_OUTPUT"')
  L.push('')
  L.push('      - name: Attendre la fin de l\'analyse')
  L.push('        run: |')
  L.push('          for i in $(seq 1 120); do')
  L.push('            S=$(curl -fsS "$API_URL/status/${{ steps.start.outputs.job }}" -H "X-API-Key: $API_KEY" \\')
  L.push('              | python3 -c "import sys,json; print(json.load(sys.stdin)[\'status\'])")')
  L.push('            echo "statut: $S"')
  L.push('            case "$S" in completed) exit 0;; failed|cancelled) exit 1;; esac')
  L.push('            sleep 20')
  L.push('          done')
  L.push('          echo "Délai dépassé"; exit 1')
  L.push('')
  L.push('      - name: Récupérer le rapport')
  L.push('        run: |')
  L.push('          curl -fsS "$API_URL/results/${{ steps.start.outputs.job }}/report.md" -H "X-API-Key: $API_KEY" -o report.md')
  L.push('          curl -fsS "$API_URL/results/${{ steps.start.outputs.job }}" -H "X-API-Key: $API_KEY" -o report.json')
  L.push('')
  L.push('      - name: Commenter la Pull Request')
  L.push('        env:')
  L.push('          GH_TOKEN: ${{ github.token }}')
  L.push('        run: gh pr comment ${{ github.event.pull_request.number }} --repo ${{ github.repository }} --body-file report.md')
  if (gate) {
    L.push('')
    L.push('      - name: Seuil de qualité')
    L.push('        run: |')
    L.push('          python3 - <<\'PY\'')
    L.push('          import json, sys')
    L.push('          r = json.load(open("report.json"))')
    L.push('          # bug confirmé par le tri (REAL) et non corrigé/prouvé')
    L.push('          bad = [o["defect"]["id"] for o in r["outcomes"]')
    L.push('                 if o["defect"].get("triage_verdict") == "REAL" and o["status"] != "FIXED"]')
    L.push('          print("Bugs confirmés non corrigés :", bad or "aucun")')
    L.push('          sys.exit(1 if bad else 0)')
    L.push('          PY')
  }
  return L.join('\n') + '\n'
}

const STEPS = [
  'Démarrez l\'API (backend) sur une machine joignable par GitHub : serveur, ou tunnel pour un essai local.',
  'Dans le dépôt analysé : Settings, Secrets and variables, Actions. Créez CODE_REPAIR_API_URL (adresse de l\'API) et CODE_REPAIR_API_KEY (si API_KEY est définie côté serveur).',
  'Ajoutez le fichier ci-dessous sous .github/workflows/code-repair.yml. À chaque Pull Request, le rapport est posté en commentaire.',
]

export default function CiPage() {
  const [maxDefects, setMaxDefects] = useState(5)
  const [gate, setGate] = useState(true)
  const [copied, setCopied] = useState(false)
  const yaml = useMemo(() => buildWorkflow({ maxDefects: Number(maxDefects) || 5, gate }), [maxDefects, gate])

  async function copy() {
    try {
      await navigator.clipboard.writeText(yaml)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      /* le texte reste sélectionnable manuellement */
    }
  }

  function download() {
    const url = URL.createObjectURL(new Blob([yaml], { type: 'text/yaml' }))
    const a = document.createElement('a')
    a.href = url
    a.download = 'code-repair.yml'
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="space-y-6">
      <div className="max-w-3xl">
        <p className="eyebrow">Intégration continue</p>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight">Brancher l'analyse sur vos Pull Requests</h1>
        <p className="mt-1 text-sm leading-relaxed text-slate-600">
          Générez un workflow GitHub Actions qui lance une analyse à chaque Pull Request, publie le rapport en
          commentaire et peut bloquer la fusion tant que des bugs confirmés ne sont pas traités.
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-[20rem_1fr]">
        <div className="space-y-4">
          <section className="card space-y-4 p-5">
            <p className="eyebrow">Paramètres</p>
            <div>
              <label htmlFor="ci-max" className="block text-sm font-medium text-slate-800">
                Défauts traités par analyse
              </label>
              <input
                id="ci-max"
                type="number"
                min="1"
                max="50"
                value={maxDefects}
                onChange={(e) => setMaxDefects(e.target.value)}
                className="input mt-1.5"
              />
            </div>
            <label className="flex items-start gap-3 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={gate}
                onChange={(e) => setGate(e.target.checked)}
                className="mt-0.5 h-4 w-4 rounded border-slate-300 text-brand-600"
              />
              <span>
                <strong className="text-slate-900">Seuil de qualité</strong> : l'étape échoue si un bug confirmé par
                le tri n'est pas corrigé et prouvé.
              </span>
            </label>
          </section>

          <section className="card p-5">
            <p className="eyebrow">Mise en place</p>
            <ol className="mt-3 space-y-3">
              {STEPS.map((s, i) => (
                <li key={s} className="flex gap-3 text-sm leading-5 text-slate-600">
                  <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-slate-900 text-[11px] font-semibold text-white">
                    {i + 1}
                  </span>
                  {s}
                </li>
              ))}
            </ol>
          </section>

          <section className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-xs leading-5 text-amber-900">
            <p className="font-semibold">Limites</p>
            <ul className="mt-1 list-inside list-disc space-y-0.5">
              <li>L'analyse porte sur la branche par défaut du dépôt, pas sur la branche de la Pull Request.</li>
              <li>Dépôts publics uniquement. L'API doit être joignable depuis GitHub.</li>
              <li>Mode sans validation humaine : aucun correctif n'est appliqué au dépôt.</li>
            </ul>
          </section>
        </div>

        <section className="card overflow-hidden">
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-2.5">
            <p className="font-mono text-xs text-slate-600">.github/workflows/code-repair.yml</p>
            <div className="flex gap-2">
              <button type="button" onClick={copy} className="btn">
                <Icon name={copied ? 'check' : 'copy'} size={15} />
                {copied ? 'Copié' : 'Copier'}
              </button>
              <button type="button" onClick={download} className="btn">
                <Icon name="download" size={15} />
                Télécharger
              </button>
            </div>
          </div>
          <pre className="max-h-[36rem] overflow-auto bg-ink-900 p-4 font-mono text-xs leading-5 text-slate-200">
            {yaml}
          </pre>
        </section>
      </div>
    </div>
  )
}
