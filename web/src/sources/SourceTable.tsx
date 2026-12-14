import { Fragment, type ReactNode, useState } from 'react';

import { submitProblem } from '../api/client';
import type { Source, SourceProgress } from '../api/schemas';
import { Status } from '../components/Status';
import { formatCount, formatWhen, languageList } from '../lib/format';
import { KindBars } from './KindBars';

interface SourceTableProps {
  sources: readonly Source[];
  details: Readonly<Record<string, SourceProgress>>;
  onOpen: (id: string) => Promise<void>;
  onRetry: (source: Source) => Promise<void>;
}

export function SourceTable({ sources, details, onOpen, onRetry }: SourceTableProps) {
  return (
    <table className="table stack">
      <TableHead />
      <tbody>
        {sources.map((source) => (
          <SourceRow
            key={source.id}
            source={source}
            progress={details[source.id]}
            onOpen={onOpen}
            onRetry={onRetry}
          />
        ))}
      </tbody>
    </table>
  );
}

export function TableHead() {
  return (
    <thead>
      <tr>
        <th scope="col">Source</th>
        <th scope="col">Status</th>
        <th scope="col">Chunks</th>
        <th scope="col">Languages</th>
        <th scope="col">Indexed</th>
      </tr>
    </thead>
  );
}

interface SourceRowProps extends Pick<SourceTableProps, 'onOpen' | 'onRetry'> {
  source: Source;
  progress: SourceProgress | undefined;
}

function SourceRow({ source, progress, onOpen, onRetry }: SourceRowProps) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const {
    id,
    kind,
    name,
    uri,
    status,
    error,
    commit_sha: commit,
    ingested_at: ingestedAt,
  } = source;
  const kindsId = `kinds-${id}`;
  const languages = languageList(source.languages);
  // A source can be ready although some of its files could not be read.
  const partly = status === 'ready' && error !== null;
  const incomplete = status === 'failed' || partly;
  let note = status === 'failed' ? error : null;
  if (partly) note = `Ready to search, but not complete: ${error}`;
  if (status === 'failed' && source.chunk_count > 0) {
    note = `The update failed. Searches use the version indexed before. ${error ?? ''}`;
  }

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setProblem(null);
    try {
      await action();
    } catch (reason) {
      // The page was hidden or left, which is no problem of the source.
      if (reason instanceof DOMException && reason.name === 'AbortError') return;
      setProblem(submitProblem(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Fragment>
      <tr className={open ? 'open' : undefined}>
        <th scope="row">
          <span className="name">{name}</span>
          {kind === 'repo' ? (
            <span className="meta mono">{uri}</span>
          ) : (
            <span className="meta">Uploaded document</span>
          )}
          {note && <span className="small reason">{note}</span>}
          <span className="row-actions">
            {incomplete && kind === 'repo' && (
              <button
                className="txt"
                type="button"
                aria-disabled={busy}
                onClick={() => {
                  if (!busy) void run(() => onRetry(source));
                }}
              >
                Try again
              </button>
            )}
            {incomplete && kind === 'doc' && (
              <a className="txt" href="#add">
                Upload it again
              </a>
            )}
            {status === 'ready' && (
              <button
                className="txt"
                type="button"
                aria-expanded={open}
                aria-controls={kindsId}
                onClick={() => {
                  setOpen(!open);
                  // Every time, because the source may have been indexed again since the last one.
                  if (!open) void run(() => onOpen(id));
                }}
              >
                {open ? 'Hide chunks by kind' : 'Show chunks by kind'}
              </button>
            )}
          </span>
          {problem && (
            <span className="small reason" role="alert">
              {problem}
            </span>
          )}
        </th>
        <td data-label="Status">
          <Status of={status} />
        </td>
        <Cell label="Chunks" none="None">
          {status === 'ready' || source.chunk_count > 0 ? (
            <span className="num">{formatCount(source.chunk_count)}</span>
          ) : null}
        </Cell>
        <Cell label="Languages" none="Not known">
          {languages}
        </Cell>
        <Cell label="Indexed" none="Not yet">
          {ingestedAt && (
            <div>
              <time className="num" dateTime={ingestedAt}>
                {formatWhen(ingestedAt)}
              </time>
              {commit && <span className="meta mono commit">{commit.slice(0, 7)}</span>}
            </div>
          )}
        </Cell>
      </tr>
      {open && (
        <tr className="kinds-row" id={kindsId}>
          <td colSpan={5}>
            {progress && Object.keys(progress.chunks_by_kind).length > 0 ? (
              <KindBars kinds={progress.chunks_by_kind} />
            ) : (
              <p className="small dim" role="status">
                {busy ? 'Loading' : 'There are no counts for this source.'}
              </p>
            )}
          </td>
        </tr>
      )}
    </Fragment>
  );
}

/** A cell that says what is missing. Narrow screens leave the empty ones out. */
function Cell({ label, none, children }: { label: string; none: string; children: ReactNode }) {
  return children ? (
    <td data-label={label}>{children}</td>
  ) : (
    <td data-label={label} className="nil">
      <span className="dim">{none}</span>
    </td>
  );
}
