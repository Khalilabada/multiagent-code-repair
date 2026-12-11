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
