import * as THREE from 'three'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js'

/**
 * Le dépôt en volume : chaque plan est un fichier, chaque barre un mot d'une ligne de code.
 * Un défaut est une ligne qui dépasse. Phases (setPhase) :
 *   0 dépôt intact · 1 détecté (rouge, sorti) · 2 corrigé, non prouvé (orange) · 3 prouvé (vert, rentré)
 * Le dernier défaut n'est jamais prouvé : il reste dehors, comme dans l'application.
 */
const FILES = 5
const LINES = 24
const PAGE = 3.1 // largeur d'un fichier : bords alignés, pour qu'une ligne sortie se voie
const GAP = 0.06
const PITCH = 0.165
const WIDTHS = [0.26, 0.5, 0.82, 1.25]
// Emplacements (fichier, ligne) choisis pour rester visibles depuis la caméra
const SLOTS = [
  [4, 7], [2, 3], [3, 13], [1, 8], [4, 19], [3, 4], [0, 2], [2, 17], [0, 12], [1, 16], [2, 10], [0, 20],
]
const STORY = 6 // défauts montrés sur l'accueil

const C = {
  tones: ['#f7f8f6', '#e9ecea', '#d5dbd7', '#2a3632'].map((c) => new THREE.Color(c)),
  red: new THREE.Color('#e2401b'),
  amber: new THREE.Color('#eb9a0c'),
  green: new THREE.Color('#0fa371'),
  grey: new THREE.Color('#8f9a94'),
  scan: new THREE.Color('#4a67f5'),
}
const RESULT = {
  FIXED: { pull: 0, color: C.green },
  AUDIT_ONLY: { pull: 1, color: C.amber },
  FAILED: { pull: 1, color: C.red },
  SKIPPED: { pull: 0.45, color: C.grey },
}
// Position de la caméra et cible par phase
const SHOTS = [
  { p: [9.4, 3.9, 11.2], t: [0.1, -0.1, 0] },
  { p: [11.2, 2.6, 9.4], t: [0.5, 0, 0] },
  { p: [8.6, 1.5, 10.4], t: [0.7, 0.1, 0.4] },
  { p: [8.8, 5.6, 10.8], t: [0.2, -0.1, 0] },
].map((s) => ({ p: new THREE.Vector3(...s.p), t: new THREE.Vector3(...s.t) }))

const clamp = (v) => Math.min(1, Math.max(0, v))
const ease = (v) => { const x = clamp(v); return x * x * (3 - 2 * x) }
const step = (from, len, v) => ease((v - from) / len)

/** Générateur déterministe : la sculpture est identique à chaque visite. */
function seeded(seed) {
  let s = seed
  return () => { s = (s * 16807) % 2147483647; return (s - 1) / 2147483646 }
}

function buildTokens() {
  const rnd = seeded(20262027)
  const tokens = []
  for (let f = 0; f < FILES; f++) {
    for (let l = 0; l < LINES; l++) {
      const slot = SLOTS.findIndex(([sf, sl]) => sf === f && sl === l)
      let x = 0
      while (x < PAGE - 0.01) {
        let w = WIDTHS[Math.floor(rnd() * WIDTHS.length)]
        const left = PAGE - x - w - GAP
        if (left < WIDTHS[0]) w = PAGE - x // dernier mot : va jusqu'au bord
        const size = WIDTHS.reduce((best, v, i) => (Math.abs(v - w) < Math.abs(WIDTHS[best] - w) ? i : best), 0)
        const r = rnd()
        tokens.push({
          size, slot, f, l,
          stretch: w / WIDTHS[size],
          tone: C.tones[r > 0.975 && slot === -1 ? 3 : r > 0.72 ? 2 : r > 0.4 ? 1 : 0],
          x: x + w / 2 - PAGE / 2 - (f - (FILES - 1) / 2) * 0.3,
          y: ((LINES - 1) / 2 - l) * PITCH,
          z: (f - (FILES - 1) / 2) * 1.08,
        })
        x += w + GAP
      }
    }
  }
  return tokens
}

export function createRepoScene(canvas, { sway = true, reducedMotion = false } = {}) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: 'high-performance' })
  renderer.toneMapping = THREE.NeutralToneMapping
  renderer.toneMappingExposure = 1.02
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = THREE.PCFShadowMap
  let ratio = Math.min(window.devicePixelRatio || 1, 1.75)
  renderer.setPixelRatio(ratio)

  const scene = new THREE.Scene()
  const pmrem = new THREE.PMREMGenerator(renderer)
  const envMap = pmrem.fromScene(new RoomEnvironment(), 0.04).texture
  scene.environment = envMap
  scene.environmentIntensity = 0.55
  const sun = new THREE.DirectionalLight('#fff6ea', 2.6)
  sun.position.set(5, 9, 6)
  sun.castShadow = true
  sun.shadow.mapSize.set(2048, 2048)
  Object.assign(sun.shadow.camera, { left: -6.5, right: 6.5, top: 6.5, bottom: -6.5, near: 1, far: 26 })
  sun.shadow.bias = -0.0004
  sun.shadow.normalBias = 0.02
  sun.shadow.radius = 5
  scene.add(sun)

  const floor = new THREE.Mesh(new THREE.PlaneGeometry(60, 60), new THREE.ShadowMaterial({ opacity: 0.17 }))
  floor.rotation.x = -Math.PI / 2
  floor.position.y = (-LINES / 2) * PITCH - 0.12
  floor.receiveShadow = true
  scene.add(floor)

  const tokens = buildTokens()
  const material = new THREE.MeshStandardMaterial({ roughness: 0.42, metalness: 0.02 })
  const meshes = WIDTHS.map((w, size) => {
    const mine = tokens.filter((t) => t.size === size)
    const mesh = new THREE.InstancedMesh(new RoundedBoxGeometry(w, 0.112, 0.36, 2, 0.03), material, mine.length)
    mine.forEach((t, i) => { t.i = i; mesh.setColorAt(i, t.tone) })
    mesh.castShadow = mesh.receiveShadow = true
    mesh.frustumCulled = false
    scene.add(mesh)
    return mesh
  })

  // Plan de lecture : la « lame » qui traverse les fichiers pendant la détection
  const blade = new THREE.Group()
  const bladeGeo = new THREE.PlaneGeometry(4.4, LINES * PITCH + 0.5)
  const glass = new THREE.MeshBasicMaterial({ color: C.scan, transparent: true, opacity: 0, side: THREE.DoubleSide, depthWrite: false })
  const edgeGeo = new THREE.EdgesGeometry(bladeGeo)
  const edge = new THREE.LineBasicMaterial({ color: C.scan, transparent: true, opacity: 0 })
  blade.add(new THREE.Mesh(bladeGeo, glass), new THREE.LineSegments(edgeGeo, edge))
  scene.add(blade)

  const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 80)
  const lookAt = new THREE.Vector3()
  const pointer = { x: 0, y: 0, sx: 0, sy: 0 }
  let phase = 0
  let goal = 0
  let statuses = null
  let offset = [0, 0]
  let zoom = 1
  let start = null
  let raf = 0
  let visible = true
  let disposed = false

  const dummy = new THREE.Object3D()
  const color = new THREE.Color()

  /** État d'un défaut : sorti de combien, retourné de combien, de quelle couleur. */
  function defectState(slot, tone) {
    if (statuses) {
      const r = RESULT[statuses[slot]]
      if (!r) return null
      const k = step(1.1 + slot * 0.08, 0.7, clock)
      return { pull: r.pull * k, flip: 0, paint: color.copy(tone).lerp(r.color, k) }
    }
    if (slot >= STORY) return null
    // Une ligne dépasse dès l'accueil : c'est ce que dit le titre
    const teaser = slot === 0 ? (reducedMotion ? 1 : step(1.5, 0.7, clock)) : 0
    const found = Math.max(teaser, step(0.34 + (FILES - 1 - SLOTS[slot][0]) * 0.07, 0.22, phase))
    const patched = step(1.35 + slot * 0.05, 0.4, phase)
    const proven = slot === STORY - 1 ? 0 : step(2.35 + slot * 0.05, 0.4, phase)
    color.copy(tone).lerp(C.red, found).lerp(C.amber, step(0.35, 0.3, patched)).lerp(C.green, proven)
    return { pull: found * (1 - proven), flip: patched, paint: color }
  }

  let clock = 0
  function update() {
    const wave = statuses ? -1 : (phase - 2.25) / 0.7 // la suite de tests repasse sur tout le dépôt
    for (const t of tokens) {
      const born = reducedMotion ? 1 : step((FILES - 1 - t.f) * 0.07 + t.l * 0.018, 0.75, clock)
      const s = t.slot >= 0 ? defectState(t.slot, t.tone) : null
      const pull = s ? s.pull : 0
      dummy.position.set(t.x + pull * 1.35 - (1 - born) * 5, t.y, t.z + pull * 0.12)
      dummy.rotation.set(s ? s.flip * Math.PI * 2 : 0, 0, 0)
      dummy.scale.set(t.stretch * Math.max(0.001, born), Math.max(0.001, born), Math.max(0.001, born))
      dummy.updateMatrix()
      const mesh = meshes[t.size]
      mesh.setMatrixAt(t.i, dummy.matrix)
      if (!s) {
        color.copy(t.tone)
        if (wave > 0 && wave < 1) {
          const d = t.l / LINES - (wave * 1.4 - 0.2)
          color.lerp(C.green, 0.55 * Math.exp(-d * d * 90))
        }
      }
      mesh.setColorAt(t.i, color)
    }
    meshes.forEach((m) => { m.instanceMatrix.needsUpdate = true; m.instanceColor.needsUpdate = true })

    const sweep = (phase - 0.2) / 0.75
    const on = statuses ? 0 : Math.sin(clamp(sweep) * Math.PI)
    glass.opacity = on * 0.1
    edge.opacity = on
    blade.visible = on > 0.001
    const z = THREE.MathUtils.lerp(3.4, -3.4, clamp(sweep))
    blade.position.set((-z / 1.08) * 0.3, 0, z)
  }

  function aim() {
    const p = statuses ? 0 : Math.min(phase, SHOTS.length - 1.001)
    const a = SHOTS[Math.floor(p)]
    const b = SHOTS[Math.min(Math.floor(p) + 1, SHOTS.length - 1)]
    const k = ease(p % 1)
    camera.position.lerpVectors(a.p, b.p, k)
    lookAt.lerpVectors(a.t, b.t, k)
    const drift = sway && !reducedMotion ? Math.sin(clock * 0.35) * 0.05 : 0
    camera.position.sub(lookAt)
      .applyAxisAngle(THREE.Object3D.DEFAULT_UP, drift - pointer.sx * 0.16)
      .multiplyScalar(zoom)
      .add(lookAt)
    camera.position.y -= pointer.sy * 0.7
    camera.lookAt(lookAt)
  }

  function resize() {
    const w = canvas.clientWidth
    const h = canvas.clientHeight
    if (!w || !h) return
    renderer.setPixelRatio(ratio)
    renderer.setSize(w, h, false)
    camera.aspect = w / h
    camera.setViewOffset(w, h, -offset[0] * w, -offset[1] * h, w, h)
    camera.updateProjectionMatrix()
  }

  let slow = 0
  let last = 0
  function frame(now) {
    raf = 0
    if (disposed) return
    start ??= now
    const dt = now - (last || now)
    last = now
    clock = (now - start) / 1000
    // Machine lente : on retire les ombres et la haute résolution plutôt que de saccader
    if (dt > 45 && dt < 400) slow += 1
    if (slow === 25) { ratio = 1; renderer.shadowMap.enabled = false; sun.castShadow = false; material.needsUpdate = true; resize() }

    const settle = reducedMotion ? 1 : 1 - Math.exp(-dt / 140)
    phase += (goal - phase) * settle
    pointer.sx += (pointer.x - pointer.sx) * settle * 0.6
    pointer.sy += (pointer.y - pointer.sy) * settle * 0.6
    update()
    aim()
    renderer.render(scene, camera)
    const moving = Math.abs(goal - phase) > 0.001 || Math.abs(pointer.x - pointer.sx) > 0.002
      || Math.abs(pointer.y - pointer.sy) > 0.002 || (!reducedMotion && clock < 3.5)
    if (visible && (moving || (sway && !reducedMotion))) request()
  }
  function request() {
    if (!raf && !disposed && visible) raf = requestAnimationFrame(frame)
  }
  function wake() {
    if (!raf) last = 0
    request()
  }

  const onPointer = (e) => {
    pointer.x = (e.clientX / window.innerWidth) * 2 - 1
    pointer.y = (e.clientY / window.innerHeight) * 2 - 1
    wake()
  }
  const watcher = new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting
    if (visible) wake()
  })
  const sizer = new ResizeObserver(() => { resize(); wake() })
  watcher.observe(canvas)
  sizer.observe(canvas)
  if (!reducedMotion) window.addEventListener('pointermove', onPointer, { passive: true })
  resize()
  request()

  return {
    setPhase(v) { if (v !== goal) { goal = v; wake() } },
    setStatuses(list) { statuses = list; start = null; wake() },
    /** Décale la sculpture dans le cadre (fraction de la largeur / hauteur) et règle le recul. */
    setFrame(x, y, distance) {
      if (offset[0] === x && offset[1] === y && zoom === distance) return
      offset = [x, y]
      zoom = distance
      resize()
      wake()
    },
    dispose() {
      disposed = true
      cancelAnimationFrame(raf)
      watcher.disconnect()
      sizer.disconnect()
      window.removeEventListener('pointermove', onPointer)
      meshes.forEach((m) => { m.geometry.dispose(); m.dispose() })
      ;[material, glass, edge, bladeGeo, edgeGeo, floor.geometry, floor.material, envMap, pmrem].forEach((o) => o.dispose())
      renderer.dispose()
    },
  }
}
