import type { Source, SourceProgress } from '../api/schemas';
import { Icon } from '../components/Icon';
import { Status } from '../components/Status';
import { formatCount, percent } from '../lib/format';
import { KindBars } from './KindBars';

const STAGES = [
  { key: 'fetch', label: 'Fetch', done: 'Fetched', unit: '' },
  { key: 'parse', label: 'Parse', done: 'Parsed', unit: '' },
  { key: 'embed', label: 'Embed', done: 'Embedded', unit: ' chunks' },
  { key: 'store', label: 'Store', done: 'Stored', unit: ' chunks' },
] as const;

const STATES = {
  done: 'done',
  running: 'in progress',
  waiting: 'waiting',
} as const;

interface IngestPanelProps {
  source: Source;
  /** Undefined until the first status answer. */
  progress: SourceProgress | undefined;
}

export function IngestPanel({ source, progress }: IngestPanelProps) {
  const current = Math.max(
    0,
    STAGES.findIndex(({ key }) => key === progress?.stage),
  );
  const { label, done, unit } = STAGES[current] ?? STAGES[0];
  const { processed = 0, total = 0, chunks_by_kind: kinds = {} } = progress ?? {};

  return (
    <section className="ingest" aria-label={`Indexing ${source.name}`}>
      <div className="head">
        <div>
          <h2 className="title-16">{source.name}</h2>
          <p className="meta mono">{source.uri}</p>
        </div>
        <Status of="running" />
      </div>
      <ol className="steps">
        {STAGES.map((stage, index) => {
          const state = index < current ? 'done' : index === current ? 'running' : 'waiting';
          return (
            <li
              key={stage.key}
              className={state}
              aria-current={state === 'running' ? 'step' : undefined}
            >
              <Icon name={state} />
              {stage.label}
              <span className="vh">, {STATES[state]}</span>
            </li>
          );
        })}
      </ol>
      {total > 0 && (
        <div>
          <div
            className="progress"
            role="progressbar"
            aria-label={label}
            aria-valuemin={0}
            aria-valuemax={total}
            aria-valuenow={Math.min(processed, total)}
          >
            {/* Keyed by stage, so the bar starts again instead of running backwards. */}
            <i key={label} style={{ width: percent(processed / total) }} />
          </div>
          <p className="small num">
            {done} {formatCount(processed)} of {formatCount(total)}
            {unit}
          </p>
        </div>
      )}
      {Object.keys(kinds).length > 0 && (
        <div>
          <p className="meta">Chunks by kind</p>
          <KindBars kinds={kinds} />
        </div>
      )}
    </section>
  );
}
