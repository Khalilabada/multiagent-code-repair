import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { listBenchmarks } from '../api.js'
import Icon, { LogoMark } from '../components/Icons.jsx'
import Sculpture from '../components/Sculpture.jsx'
import { AGENTS } from '../status.js'

// Chaque chapitre amène la sculpture à une phase (voir three/repoScene.js)
const CHAPTERS = [
  {
    phase: 0.15,
    title: 'Votre dépôt est copié, jamais touché.',
    text: "Le système clone le projet dans un dossier à part, repère ses modules, ses dépendances et ses tests, puis lance la suite d'origine dans Docker. C'est le point de comparaison de tout ce qui suit.",
  },
  {
    phase: 1.05,
    dot: 'bg-found',
    title: 'Les lignes suspectes sortent du rang.',
    text: "Ruff, mypy et Semgrep cherchent les erreurs certaines. Une IA lit ensuite les fonctions une par une pour trouver les erreurs de logique. Vous choisissez lesquelles réparer.",
  },
  {
    phase: 2,
    dot: 'bg-pending',
    title: "D'abord un test qui échoue. Ensuite le correctif.",
    text: "L'agent écrit un test qui montre le bug, vérifie qu'il est rouge, puis modifie le moins de code possible. À ce stade la correction est plausible, donc orange : rien n'est encore prouvé.",
  },
  {
    phase: 3,
    dot: 'bg-proven',
    title: 'Vert et sans régression, la ligne rentre.',
    text: "Le même test doit passer au vert et la suite d'origine ne doit rien perdre. Regardez la ligne restée dehors : elle n'a pas pu être prouvée, alors le système vous la laisse au lieu de l'annoncer corrigée.",
  },
]

const PROOF = [
  ['L3', 'Test rouge puis vert, aucune régression', 'bg-proven', 'w-full'],
  ['L2', 'Test rouge puis vert, régressions vérifiées en partie', 'bg-proven/60', 'w-3/4'],
  ['L1', 'Contrôles statiques réussis, correction non testée', 'bg-pending', 'w-1/2'],
  ['L0', 'Syntaxe valide, rien de plus', 'bg-slate-400', 'w-1/4'],
]

const pct = (v) => (v == null ? 'non mesuré' : `${Math.round(v * 100)} %`)

/** Dernières mesures enregistrées, cas fabriqués et vrais bugs côte à côte : sans masquer la seconde colonne. */
function Measures() {
  const [runs, setRuns] = useState(null)
  useEffect(() => {
    let alive = true
    listBenchmarks().then((r) => alive && setRuns(r)).catch(() => alive && setRuns([]))
    return () => { alive = false }
  }, [])
  const synthetic = runs?.find((r) => !r.real)
  const real = runs?.find((r) => r.real)
  if (!synthetic || !real) return null
  const cols = [
    ['Bugs fabriqués', synthetic],
    ['Vrais bugs de projets publics', real],
  ]
  return (
    <section className="border-t border-slate-300 py-20 lg:py-28">
      <div className="mx-auto grid max-w-6xl gap-12 px-5 sm:px-8 lg:grid-cols-[1fr_1.4fr]">
        <div>
          <h2 className="landing-h2">Ce que nous avons mesuré, y compris ce qui ne marche pas encore.</h2>
          <p className="mt-5 max-w-md leading-7 text-slate-600">
            Le système corrige bien les bugs qu'il trouve sur nos cas de test. Trouver un bug subtil dans un grand
            projet réel reste la partie difficile.
          </p>
          <Link to="/evaluation" className="mt-6 inline-flex items-center gap-2 font-semibold text-slate-900 underline decoration-2 underline-offset-4">
            Voir toutes les mesures <Icon name="arrow" size={16} />
          </Link>
        </div>
        <div className="grid gap-8 sm:grid-cols-2">
          {cols.map(([title, run]) => (
            <div key={title}>
              <h3 className="font-semibold">{title}</h3>
              <p className="text-sm text-slate-500">{run.summary.cases} essais, le {run.meta.date.slice(0, 10)}</p>
              <dl className="mt-4 divide-y divide-slate-300 border-y border-slate-300">
                {[
                  ['Bugs détectés', run.summary.detection_recall],
                  ['Corrigés et prouvés', run.summary.proven_fix_rate],
                ].map(([k, v]) => (
                  <div key={k} className="py-4">
                    <dt className="text-sm text-slate-600">{k}</dt>
                    <dd className="landing-figure">{pct(v)}</dd>
                  </div>
                ))}
                <div className="py-4">
                  <dt className="text-sm text-slate-600">Fausses preuves</dt>
                  <dd className="landing-figure">{run.summary.false_proofs}</dd>
                </div>
              </dl>
            </div>
          ))}
        </div>
      </div>
    </section>
  )
}

function useWide() {
  const [wide, setWide] = useState(() => window.matchMedia('(min-width: 1024px)').matches)
  useEffect(() => {
    const mq = window.matchMedia('(min-width: 1024px)')
    const on = () => setWide(mq.matches)
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [])
  return wide
}

function RepoForm({ dark = false }) {
  const navigate = useNavigate()
  const [url, setUrl] = useState('')
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        navigate(`/analyser?url=${encodeURIComponent(url.trim())}`)
      }}
      className={`flex max-w-xl flex-col gap-2 rounded-xl border p-2 sm:flex-row ${
        dark ? 'border-ink-700 bg-ink-800' : 'border-slate-300 bg-white/85 shadow-card backdrop-blur'
      }`}
    >
      <input
        type="url"
        required
        value={url}
        onChange={(e) => setUrl(e.target.value)}
        aria-label="Adresse du dépôt GitHub"
        placeholder="https://github.com/proprietaire/depot"
        className={`min-w-0 flex-1 rounded-md bg-transparent px-3 py-2.5 font-mono text-sm ${
          dark ? 'text-white placeholder:text-slate-400' : 'text-slate-900 placeholder:text-slate-500'
        }`}
      />
      <button
        type="submit"
        className={`inline-flex items-center justify-center gap-2 rounded-md px-5 py-2.5 text-sm font-semibold transition ${
          dark ? 'bg-white text-ink-900 hover:bg-slate-200' : 'bg-ink-900 text-white hover:bg-ink-700'
        }`}
      >
        Analyser ce dépôt
      </button>
    </form>
  )
}

export default function Landing() {
  const wide = useWide()
  const scene = useRef(null)
  const stops = useRef([])

  // Le défilement pilote la scène directement, sans repasser par React
  const sync = useCallback(() => {
    if (!scene.current) return
    const middle = window.innerHeight / 2
    const at = stops.current.filter(Boolean).map((el) => {
      const r = el.getBoundingClientRect()
      return { y: r.top + r.height / 2 - middle, phase: Number(el.dataset.phase) }
    })
    let i = at.findIndex((s) => s.y > 0)
    if (i === -1) i = at.length
    const a = at[Math.max(0, i - 1)]
    const b = at[Math.min(at.length - 1, i)]
    const k = a === b ? 0 : -a.y / (b.y - a.y)
    scene.current.setPhase(a.phase + (b.phase - a.phase) * k)
  }, [])
  const onReady = useCallback((s) => { scene.current = s; if (s) sync() }, [sync])
  useEffect(() => {
    window.addEventListener('scroll', sync, { passive: true })
    window.addEventListener('resize', sync)
    return () => {
      window.removeEventListener('scroll', sync)
      window.removeEventListener('resize', sync)
    }
  }, [sync])

  return (
    <div className="bg-slate-200 text-slate-800">
      <a href="#contenu" className="skip-link">Aller au contenu</a>
      <header className="absolute inset-x-0 top-0 z-20">
        <div className="mx-auto flex h-20 max-w-7xl items-center justify-between px-5 sm:px-8">
          <Link to="/" className="flex items-center gap-3 font-semibold text-slate-900">
            <LogoMark size={32} />
            <span className="hidden sm:inline">Multiagent Code Repair</span>
          </Link>
          <nav aria-label="Navigation de l'accueil" className="flex items-center gap-6 text-sm font-medium">
            <Link to="/memoire" className="hidden text-slate-700 hover:text-slate-900 md:inline">Mémoire RAG</Link>
            <Link to="/evaluation" className="hidden text-slate-700 hover:text-slate-900 md:inline">Évaluation</Link>
            <Link to="/tableau-de-bord" className="btn-primary">Ouvrir la plateforme</Link>
          </nav>
        </div>
      </header>

      <main id="contenu">
        <div className="relative">
          <div className="pointer-events-none sticky top-0 h-screen overflow-hidden">
            <Sculpture sway onReady={onReady} frame={wide ? [0.22, 0, 1.06] : [0.01, -0.22, 1.85]} />
          </div>

          <div className="relative -mt-[100vh]">
            <section
              ref={(el) => { stops.current[0] = el }}
              data-phase="0"
              className="mx-auto flex min-h-screen max-w-7xl flex-col justify-end px-5 pb-10 pt-24 sm:px-8 lg:justify-center lg:pb-0"
            >
              <div className="lg:max-w-[36rem]">
                <h1 className="landing-h1">Un bug, c'est une ligne qui dépasse.</h1>
                <p className="mt-6 max-w-lg text-lg leading-8 text-slate-700">
                  Six agents lisent votre dépôt Python, trouvent les lignes suspectes et les corrigent dans une copie
                  isolée. Une correction n'est annoncée que si un test l'a prouvée.
                </p>
                <div className="mt-8"><RepoForm /></div>
              </div>
            </section>

            {CHAPTERS.map((c, i) => (
              <section
                key={c.title}
                ref={(el) => { stops.current[i + 1] = el }}
                data-phase={c.phase}
                className="mx-auto flex min-h-screen max-w-7xl items-end px-5 pb-10 sm:px-8 lg:items-center lg:pb-0"
              >
                <div className="rounded-xl bg-slate-200/90 p-5 backdrop-blur lg:max-w-md lg:bg-transparent lg:p-0 lg:backdrop-blur-none">
                  {c.dot && <span className={`mb-5 block h-3 w-16 rounded-sm ${c.dot}`} />}
                  <h2 className="landing-h2">{c.title}</h2>
                  <p className="mt-4 leading-7 text-slate-700">{c.text}</p>
                </div>
              </section>
            ))}
          </div>
        </div>

        <section className="relative bg-slate-100 py-20 lg:py-28">
          <div className="mx-auto grid max-w-6xl gap-12 px-5 sm:px-8 lg:grid-cols-[1fr_1.4fr]">
            <div>
              <h2 className="landing-h2">Chaque correctif porte son niveau de preuve.</h2>
              <p className="mt-5 max-w-md leading-7 text-slate-600">
                Vous voyez tout de suite ce qui est démontré et ce qui reste à relire. Rien n'est fusionné sans vous.
              </p>
            </div>
            <ul className="space-y-6">
              {PROOF.map(([level, label, bg, width]) => (
                <li key={level}>
                  <div className="flex items-baseline gap-4">
                    <span className="w-8 font-mono text-sm font-semibold">{level}</span>
                    <span className="text-slate-700">{label}</span>
                  </div>
                  <div className={`ml-12 mt-2 h-3 rounded-sm ${bg} ${width} max-w-[calc(100%-3rem)]`} />
                </li>
              ))}
            </ul>
          </div>
        </section>

        <Measures />

        <section className="border-t border-slate-300 bg-slate-100 py-20 lg:py-28">
          <div className="mx-auto max-w-6xl px-5 sm:px-8">
            <h2 className="landing-h2 max-w-2xl">Six agents, une responsabilité chacun.</h2>
            <ul className="mt-12 grid gap-x-12 sm:grid-cols-2">
              {AGENTS.map((a) => (
                <li key={a.key} className="flex gap-4 border-t border-slate-300 py-5">
                  <Icon name={a.icon} size={22} className="mt-0.5 shrink-0 text-slate-900" />
                  <div>
                    <h3 className="font-semibold">{a.name}</h3>
                    <p className="text-sm leading-6 text-slate-600">{a.role}</p>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        </section>
      </main>

      <footer className="bg-ink-900 text-slate-300">
        <div className="mx-auto max-w-6xl px-5 py-20 sm:px-8 lg:py-24">
          <h2 className="landing-h2 max-w-2xl !text-white">Quelles lignes dépassent chez vous ?</h2>
          <div className="mt-8"><RepoForm dark /></div>
          <p className="mt-16 border-t border-ink-700 pt-6 text-sm text-slate-400">
            Projet de fin d'études 2026-2027, Azza Jaziri et Khalil Ben Abada. Dépôts Python publics.
          </p>
        </div>
      </footer>
    </div>
  )
}
