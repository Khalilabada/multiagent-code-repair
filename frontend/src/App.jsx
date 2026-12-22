import { lazy, Suspense } from 'react'
import { BrowserRouter, Link, NavLink, Outlet, Route, Routes } from 'react-router-dom'
import Icon, { LogoMark } from './components/Icons.jsx'
import Landing from './pages/Landing.jsx'

const Overview = lazy(() => import('./pages/Overview.jsx'))
const Analyse = lazy(() => import('./pages/Analyse.jsx'))
const Job = lazy(() => import('./pages/Job.jsx'))
const History = lazy(() => import('./pages/History.jsx'))
const Memory = lazy(() => import('./pages/Memory.jsx'))
const Evaluation = lazy(() => import('./pages/Evaluation.jsx'))
const CiPage = lazy(() => import('./pages/CiPage.jsx'))

const NAV = [
  { to: '/tableau-de-bord', label: 'Tableau de bord', icon: 'grid' },
  { to: '/analyser', label: 'Nouvelle analyse', icon: 'search' },
  { to: '/history', label: 'Historique', icon: 'history' },
  { to: '/memoire', label: 'Mémoire RAG', icon: 'memory' },
  { to: '/evaluation', label: 'Évaluation', icon: 'gauge' },
  { to: '/ci', label: 'Intégration CI', icon: 'workflow' },
]

/** Espace de travail : navigation à gauche (en haut sur mobile), page à droite. */
function Workspace() {
  return (
    <div className="lg:grid lg:min-h-screen lg:grid-cols-[15rem_1fr]">
      <a href="#contenu" className="skip-link">Aller au contenu</a>
      <aside className="no-print border-b border-slate-200 bg-slate-50 lg:sticky lg:top-0 lg:h-screen lg:border-b-0 lg:border-r">
        <Link to="/" className="flex items-center gap-3 px-5 pb-2 pt-4 lg:pb-6 lg:pt-6">
          <LogoMark />
          <span className="text-sm font-semibold leading-tight text-slate-900">Multiagent Code Repair</span>
        </Link>
        <nav aria-label="Navigation principale" className="flex gap-1 overflow-x-auto px-3 pb-3 lg:flex-col">
          {NAV.map((n) => (
            <NavLink
              key={n.to}
              to={n.to}
              className={({ isActive }) =>
                `flex shrink-0 items-center gap-2.5 rounded-md px-3 py-2 text-sm font-medium transition ${
                  isActive ? 'bg-ink-900 text-white' : 'text-slate-600 hover:bg-slate-200/70 hover:text-slate-900'
                }`
              }
            >
              <Icon name={n.icon} size={17} />
              {n.label}
            </NavLink>
          ))}
        </nav>
      </aside>
      <div className="min-w-0">
        <main id="contenu" className="mx-auto max-w-6xl px-4 py-8 sm:px-8 lg:py-10">
          <Suspense fallback={<p className="text-sm text-slate-500">Chargement...</p>}>
            <Outlet />
          </Suspense>
        </main>
      </div>
    </div>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route element={<Workspace />}>
          <Route path="/tableau-de-bord" element={<Overview />} />
          <Route path="/analyser" element={<Analyse />} />
          <Route path="/jobs/:jobId" element={<Job />} />
          <Route path="/history" element={<History />} />
          <Route path="/memoire" element={<Memory />} />
          <Route path="/evaluation" element={<Evaluation />} />
          <Route path="/ci" element={<CiPage />} />
          <Route
            path="*"
            element={
              <div>
                <h1 className="page-title">Page introuvable</h1>
                <Link className="mt-3 inline-block font-medium text-brand-700 underline" to="/">
                  Retour à l'accueil
                </Link>
              </div>
            }
          />
        </Route>
      </Routes>
    </BrowserRouter>
  )
}
