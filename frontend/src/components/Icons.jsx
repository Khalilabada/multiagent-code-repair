/** Icônes SVG (trait 1.75, 20x20) : aucune émoticône ni glyphe Unicode décoratif dans l'interface. */
const base = {
  width: 20,
  height: 20,
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.75,
  strokeLinecap: 'round',
  strokeLinejoin: 'round',
  'aria-hidden': true,
}

const PATHS = {
  check: <path d="M5 12.5l4.5 4.5L19 7.5" />,
  alert: (
    <>
      <path d="M12 8v5" />
      <path d="M12 16.5v.01" />
      <path d="M10.3 3.9L2.6 17.2A2 2 0 0 0 4.3 20h15.4a2 2 0 0 0 1.7-2.8L13.7 3.9a2 2 0 0 0-3.4 0z" />
    </>
  ),
  x: <path d="M6 6l12 12M18 6L6 18" />,
  clock: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3 2" />
    </>
  ),
  repo: (
    <>
      <path d="M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3V4z" />
      <path d="M5 17a3 3 0 0 1 3-3h11" />
    </>
  ),
  search: (
    <>
      <circle cx="11" cy="11" r="6.5" />
      <path d="M20 20l-4.2-4.2" />
    </>
  ),
  layers: (
    <>
      <path d="M12 3l9 5-9 5-9-5 9-5z" />
      <path d="M3 13l9 5 9-5" />
    </>
  ),
  wrench: <path d="M14.7 6.3a4 4 0 0 0 5 5L12 19a2.1 2.1 0 0 1-3-3l7.7-7.7zM8 8L5 5" />,
  flask: (
    <>
      <path d="M9 3h6M10 3v6l-5.5 9.2A1.5 1.5 0 0 0 5.8 20h12.4a1.5 1.5 0 0 0 1.3-1.8L14 9V3" />
      <path d="M7.5 14h9" />
    </>
  ),
  cpu: (
    <>
      <rect x="6" y="6" width="12" height="12" rx="2" />
      <path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4" />
    </>
  ),
  shield: (
    <>
      <path d="M12 3l8 3v6c0 4.5-3.2 8-8 9-4.8-1-8-4.5-8-9V6l8-3z" />
      <path d="M8.5 12l2.5 2.5 4.5-5" />
    </>
  ),
  user: (
    <>
      <circle cx="12" cy="8" r="3.5" />
      <path d="M5 20a7 7 0 0 1 14 0" />
    </>
  ),
  download: (
    <>
      <path d="M12 4v11M7.5 11L12 15.5 16.5 11" />
      <path d="M5 20h14" />
    </>
  ),
  history: (
    <>
      <path d="M4 12a8 8 0 1 0 2.6-5.9" />
      <path d="M4 4v4h4" />
      <path d="M12 8v4l3 2" />
    </>
  ),
  workflow: (
    <>
      <rect x="3" y="4" width="6" height="6" rx="1.2" />
      <rect x="15" y="14" width="6" height="6" rx="1.2" />
      <path d="M9 7h3a3 3 0 0 1 3 3v4" />
    </>
  ),
  copy: (
    <>
      <rect x="8" y="8" width="12" height="12" rx="2" />
      <path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" />
    </>
  ),
  arrow: <path d="M5 12h14M13 6l6 6-6 6" />,
  diff: (
    <>
      <path d="M8 4v10a3 3 0 0 0 3 3h5" />
      <circle cx="6" cy="4" r="2" />
      <circle cx="18" cy="17" r="2" />
    </>
  ),
}

export default function Icon({ name, size = 20, className = '' }) {
  return (
    <svg {...base} width={size} height={size} className={className}>
      {PATHS[name]}
    </svg>
  )
}

/** Marque du produit : un noeud central relié à trois agents (architecture multi-agent). */
export function LogoMark({ size = 28 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" aria-hidden="true">
      <rect width="32" height="32" rx="7" fill="#2554e0" />
      <circle cx="16" cy="16" r="3.2" fill="#fff" />
      <circle cx="8" cy="9" r="2" fill="#bdd1ff" />
      <circle cx="24" cy="9" r="2" fill="#bdd1ff" />
      <circle cx="16" cy="25" r="2" fill="#bdd1ff" />
      <path d="M9.5 10.3l4.6 3.8M22.5 10.3l-4.6 3.8M16 19.2V23" stroke="#fff" strokeWidth="1.4" strokeLinecap="round" />
    </svg>
  )
}
