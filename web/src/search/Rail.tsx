import { useState } from 'react';

import type { SearchResponse } from '../api/schemas';
import { FoldButton } from '../components/FoldButton';
import { percent } from '../lib/format';
import { RankMap } from './RankMap';

interface RailProps {
  response: SearchResponse;
  active: string | null;
  onActivate: (key: string | null) => void;
}

export function Rail({ response, active, onActivate }: RailProps) {
  return (
    <aside className="rail" aria-label="Why this order">
      {response.mode === 'hybrid' && (
        <RankMapPanel response={response} active={active} onActivate={onActivate} />
      )}
      <TimePanel response={response} />
    </aside>
  );
}

function RankMapPanel({ response, active, onActivate }: RailProps) {
  const [open, setOpen] = useState(false);
  const total = response.results.length;
  const shown = response.results.slice(0, 10);
  const single = shown.filter(({ explain }) => !explain.keyword || !explain.vector).length;

  let which = `these ${total} results`;
  if (total > shown.length) which = `the first ${shown.length} results`;
  if (total === 1) which = 'this result';

  return (
    <section className="panel">
      <FoldButton
        label="Rank map"
        summary={single > 0 ? `${single} found by one side` : 'All found by both sides'}
        open={open}
        controls="rank-map"
        onToggle={() => {
          setOpen(!open);
        }}
      />
      <h2>Rank map</h2>
      <p className="meta">
        Where each side ranked {which}.{' '}
        {single > 0 && `${single} ${single === 1 ? 'was' : 'were'} found by one side only.`}
      </p>
      <div className={open ? 'fold-body open' : 'fold-body'} id="rank-map">
        <RankMap
          results={shown}
          candidates={response.candidates}
          active={active}
          onActivate={onActivate}
        />
      </div>
    </section>
  );
}

const STAGES = [
  { key: 'embed', label: 'Embed', color: 'var(--vec)' },
  { key: 'keyword', label: 'Keyword', color: 'var(--kw)' },
  { key: 'vector', label: 'Vector', color: 'var(--vec)' },
  { key: 'fuse', label: 'Fuse', color: 'var(--fused)' },
  { key: 'explain', label: 'Explain', color: 'var(--fused)' },
] as const;

function TimePanel({ response }: { response: SearchResponse }) {
  const [open, setOpen] = useState(false);
  const { total, ...timings } = response.timings_ms;
  const stages = STAGES.flatMap(({ key, label, color }) => {
    const ms = timings[key];
    return ms === null ? [] : [{ label, color, ms }];
  });
  // Stages that add up to more than the total must have overlapped. Anything less proves nothing.
  const overlap = response.mode === 'hybrid' && stages.reduce((sum, { ms }) => sum + ms, 0) > total;

  return (
    <section className="panel">
      <FoldButton
        label="Time"
        summary={`${total.toFixed(1)} ms`}
        open={open}
        controls="time"
        onToggle={() => {
          setOpen(!open);
        }}
      />
      <h2>Time</h2>
      <p className="meta">
        {overlap
          ? 'Keyword runs at the same time as Embed and Vector, so the stages add up to more than the total.'
          : 'Total is the whole search on the server, including waiting and work between the stages.'}
      </p>
      <ul className={open ? 'fold-body time open' : 'fold-body time'} id="time">
        {stages.map(({ label, color, ms }) => (
          <li key={label}>
            <span>{label}</span>
            <span className="track">
              <i style={{ width: percent(total > 0 ? ms / total : 0), background: color }} />
            </span>
            <span className="num">{ms.toFixed(1)} ms</span>
          </li>
        ))}
        <li>
          <b>Total</b>
          <span className="track">
            <i style={{ width: '100%', background: 'var(--line-strong)' }} />
          </span>
          <b className="num">{total.toFixed(1)} ms</b>
        </li>
      </ul>
    </section>
  );
}
