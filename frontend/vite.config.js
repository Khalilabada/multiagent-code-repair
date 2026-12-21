import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Le front appelle /api/* ; Vite le redirige vers FastAPI (port 8000 par défaut, ou VITE_API_TARGET)
// en retirant le préfixe /api.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: process.env.VITE_API_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})

// Tailwind : thème (couleurs brand/ink) défini dans tailwind.config.js ; modifier ce fichier force Vite à recharger la config.
