import { formatCount, percent } from '../lib/format';

const ORDER = ['function', 'method', 'class', 'section', 'paragraph'];

/** How many chunks of each kind a source has, in a fixed order so that sources compare. */
export function KindBars({ kinds }: { kinds: Record<string, number> }) {
  const position = (kind: string) => (ORDER.includes(kind) ? ORDER.indexOf(kind) : ORDER.length);
  const rows = Object.entries(kinds).sort(([a], [b]) => position(a) - position(b));
  const largest = Math.max(1, ...Object.values(kinds));
  return (
    <ul className="kinds">
      {rows.map(([kind, chunks]) => (
        <li key={kind}>
          <span>{kind.charAt(0).toUpperCase() + kind.slice(1)}</span>
          <span className="track">
            <i style={{ width: percent(chunks / largest) }} />
          </span>
          <span className="num">{formatCount(chunks)}</span>
        </li>
      ))}
    </ul>
  );
}
