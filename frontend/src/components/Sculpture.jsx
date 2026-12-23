import { useEffect, useRef, useState } from 'react'

const reduced = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

/**
 * Sculpture 3D du dépôt. three.js n'est chargé que si ce composant est affiché ; sans WebGL,
 * la page reste complète (la scène est décorative, tout ce qu'elle dit est aussi écrit).
 * phase : étape du récit (0 à 3) · statuses : résultats réels à afficher · onReady : pilotage direct (défilement).
 */
export default function Sculpture({ phase = 0, statuses = null, sway = false, frame = [0, 0, 1], onReady, className = '' }) {
  const canvas = useRef(null)
  const [ready] = useState(() => onReady)
  const [scene, setScene] = useState(null)
  const [shown, setShown] = useState(false)

  useEffect(() => {
    let alive = true
    let made = null
    import('../three/repoScene.js')
      .then(({ createRepoScene }) => {
        if (!alive) return
        made = createRepoScene(canvas.current, { sway, reducedMotion: reduced() })
        setScene(made)
        setShown(true)
        ready?.(made)
      })
      .catch((err) => console.warn('Scène 3D indisponible :', err))
    return () => {
      alive = false
      ready?.(null)
      made?.dispose()
    }
  }, [sway, ready])

  useEffect(() => {
    if (scene && !ready) scene.setPhase(phase)
  }, [scene, phase, ready])

  const key = statuses?.join()
  useEffect(() => {
    if (scene && key !== undefined) scene.setStatuses(key ? key.split(',') : [])
  }, [scene, key])

  const [x, y, distance] = frame
  useEffect(() => {
    scene?.setFrame(x, y, distance)
  }, [scene, x, y, distance])

  return (
    <canvas
      ref={canvas}
      aria-hidden="true"
      className={`block h-full w-full transition-opacity duration-700 ${shown ? 'opacity-100' : 'opacity-0'} ${className}`}
    />
  )
}
