# Frontend — Multiagent Code Repair

React 19 + Vite + Tailwind. Pages : `Home` (formulaire d'analyse), `Job` (suivi en direct par SSE, tableau de bord des défauts, export JSON/Markdown/PDF).

```bash
npm install
npm run dev      # http://localhost:5173, proxy /api -> http://127.0.0.1:8000
npm run build    # build de production (dist/)
npm run lint
```

En production, définir `VITE_API_URL` vers l'URL de l'API.
