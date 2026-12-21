import { BrowserRouter, Link, NavLink, Route, Routes } from 'react-router-dom'
import Icon, { LogoMark } from './components/Icons.jsx'
import CiPage from './pages/CiPage.jsx'
import History from './pages/History.jsx'
import Home from './pages/Home.jsx'
import Job from './pages/Job.jsx'

const NAV = [
  { to: '/', label: 'Nouvelle analyse', icon: 'search', end: true },
  { to: '/history', label: 'Historique', icon: 'history' },
  { to: '/ci', label: 'Intégration CI', icon: 'workflow' },
]

export default function App() {
  return (
    <BrowserRouter>
      <header className="no-print bg-ink-900 text-white">
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between px-4">
          <Link to="/" className="flex items-center gap-3">
            <LogoMark />
            <span className="leading-tight">
              <span className="block text-sm font-semibold tracking-tight">Multiagent Code Repair</span>
              <span className="block text-[11px] text-slate-400">Détection, correction et preuve par les tests</span>
            </span>
          </Link>
          <nav className="flex items-center gap-1" aria-label="Navigation principale">
            {NAV.map((n) => (
              <NavLink
                key={n.to}
                to={n.to}
                end={n.end}
                className={({ isActive }) =>
                  `flex items-center gap-2 rounded-md px-3 py-1.5 text-sm transition ${
                    isActive ? 'bg-ink-700 text-white' : 'text-slate-300 hover:bg-ink-800 hover:text-white'
                  }`
                }
              >
                <Icon name={n.icon} size={16} />
                <span className="hidden sm:inline">{n.label}</span>
              </NavLink>
            ))}
          </nav>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-4 py-8">
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/jobs/:jobId" element={<Job />} />
          <Route path="/history" element={<History />} />
          <Route path="/ci" element={<CiPage />} />
          <Route
            path="*"
            element={
              <p className="text-slate-600">
                Page introuvable.{' '}
                <Link className="font-medium text-brand-700 underline" to="/">
                  Retour à l'accueil
                </Link>
              </p>
            }
          />
        </Routes>
      </main>
      <footer className="no-print mx-auto max-w-6xl px-4 pb-8 text-xs text-slate-500">
        Projet de fin d'études, Azza Jaziri et Khalil Ben Abada. Le dépôt analysé n'est jamais modifié.
      </footer>
    </BrowserRouter>
  )
}
