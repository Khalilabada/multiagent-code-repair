/** Diff unifié coloré (T3.3) : lignes ajoutées en vert, supprimées en rouge, en-têtes @@ en bleu. */
function lineClass(line) {
  if (line.startsWith('+++') || line.startsWith('---')) return 'bg-slate-100 text-slate-500'
  if (line.startsWith('@@')) return 'bg-sky-50 text-sky-700'
  if (line.startsWith('+')) return 'bg-emerald-50 text-emerald-800'
  if (line.startsWith('-')) return 'bg-red-50 text-red-800'
  return 'text-slate-600'
}

function parseDiff(diff) {
  return (diff || '').replace(/\r\n/g, '\n').split('\n').filter((l, i, a) => !(i === a.length - 1 && l === ''))
}

export default function DiffView({ diff }) {
  const lines = parseDiff(diff)
  if (lines.length === 0) {
    return <p className="text-sm italic text-slate-400">Aucun diff disponible.</p>
  }
  return (
    <div className="overflow-x-auto rounded-md border border-slate-200 font-mono text-xs leading-5">
      {lines.map((line, i) => (
        <div key={i} className={`whitespace-pre px-3 ${lineClass(line)}`}>
          {line || ' '}
        </div>
      ))}
    </div>
  )
}
