import { BrowserRouter, Link, Route, Routes } from 'react-router-dom'
import Home from './pages/Home.jsx'
import Job from './pages/Job.jsx'

export default function App() {
  return (
    <BrowserRouter>
      <header className="no-print border-b border-slate-200 bg-slate-900 text-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-3">
          <Link to="/" className="text-lg font-semibold tracking-tight">
            Multiagent Code Repair
          </Link>
          <span className="text-xs text-slate-400">Réparation automatique de code, prouvée par les tests</span>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-4 py-8">
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/jobs/:jobId" element={<Job />} />
          <Route
            path="*"
            element={
              <p className="text-slate-600">
                Page introuvable.{' '}
                <Link className="text-indigo-600 underline" to="/">
                  Retour à l'accueil
                </Link>
              </p>
            }
          />
        </Routes>
      </main>
    </BrowserRouter>
  )
}
