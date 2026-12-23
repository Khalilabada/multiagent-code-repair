import axios from 'axios'

// En dev : proxy Vite (/api -> FastAPI). En production : définir VITE_API_URL.
export const API_BASE = import.meta.env.VITE_API_URL || '/api'

const http = axios.create({ baseURL: API_BASE, timeout: 30000 })

/** Message d'erreur lisible, y compris les erreurs de validation FastAPI (422). */
export function errorMessage(err) {
  const detail = err?.response?.data?.detail
  if (Array.isArray(detail)) {
    return detail.map((d) => d.msg?.replace(/^Value error, /, '') || 'Valeur invalide').join(' ; ')
  }
  if (typeof detail === 'string') return detail
  if (err?.code === 'ERR_NETWORK') return "L'API est injoignable. Le backend est-il lancé (uvicorn main:app) ?"
  return err?.message || 'Erreur inconnue'
}

export async function startAnalysis(payload) {
  const { data } = await http.post('/analyze', payload)
  return data
}

export async function getStatus(jobId) {
  const { data } = await http.get(`/status/${jobId}`)
  return data
}

export async function getResults(jobId) {
  const { data } = await http.get(`/results/${jobId}`)
  return data
}

export const eventsUrl = (jobId) => `${API_BASE}/events/${jobId}`
export const reportUrl = (jobId, kind) => `${API_BASE}/results/${jobId}/report.${kind}`

export async function setDecision(jobId, defectId, decision, comment = '') {
  const { data } = await http.post(`/results/${jobId}/decisions`, { defect_id: defectId, decision, comment })
  return data
}

export const patchesUrl = (jobId) => `${API_BASE}/results/${jobId}/patches.diff`

export async function createPullRequest(jobId, payload = {}) {
  const { data } = await http.post(`/results/${jobId}/pull-request`, payload, { timeout: 120000 })
  return data
}

export async function cancelJob(jobId) {
  const { data } = await http.post(`/jobs/${jobId}/cancel`)
  return data
}

export async function getCandidates(jobId) {
  const { data } = await http.get(`/jobs/${jobId}/candidates`)
  return data
}

/** selected : [{ defect_id, hint }] — liste vide = ne rien réparer. */
export async function submitSelection(jobId, selected) {
  const { data } = await http.post(`/jobs/${jobId}/selection`, { selected })
  return data
}

export async function getMemory() {
  const { data } = await http.get('/memory', { timeout: 60000 }) // le premier appel charge ChromaDB
  return data
}

export async function searchMemory(q) {
  const { data } = await http.get('/memory/search', { params: { q }, timeout: 60000 })
  return data
}

export async function listBenchmarks() {
  const { data } = await http.get('/benchmarks')
  return data
}

/** Historique : liste des analyses connues du serveur (la plus récente en premier). */
export async function listJobs() {
  const { data } = await http.get('/jobs')
  return [...data].sort((a, b) => (b.created_at || 0) - (a.created_at || 0))
}
