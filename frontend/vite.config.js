import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

// Le front appelle /api/* ; Vite le redirige vers FastAPI (port 8000 par défaut, ou VITE_API_TARGET)
// en retirant le préfixe /api.
// Clé d'API : si backend/.env définit API_KEY, mettre la même valeur dans frontend/.env.local (API_KEY=...).
// Le proxy l'ajoute côté serveur : elle n'entre jamais dans le navigateur (pas de préfixe VITE_), et elle
// couvre aussi EventSource et les liens de téléchargement, qui ne peuvent pas envoyer d'en-tête.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  return {
    plugins: [react()],
    server: {
      proxy: {
        '/api': {
          target: env.VITE_API_TARGET || 'http://127.0.0.1:8000',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/api/, ''),
          headers: env.API_KEY ? { 'X-API-Key': env.API_KEY } : undefined,
        },
      },
    },
  }
})

// Tailwind : thème (couleurs brand/ink) défini dans tailwind.config.js ; modifier ce fichier force Vite à recharger la config.
