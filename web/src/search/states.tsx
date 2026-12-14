import { useEffect, useState } from 'react';
import { Link } from 'wouter';

import { type ApiError, getFirstEvalSet } from '../api/client';
import type { EvalSet, Source } from '../api/schemas';
import { ErrorPanel } from '../components/ErrorPanel';
import type { SearchParams } from './params';

type Change = (change: Partial<SearchParams>) => void;

export function NothingIndexed({ sources }: { sources: readonly Source[] }) {
  const active = sources.filter(({ status }) => status === 'queued' || status === 'running');
  if (active.length > 0) {
    return (
      <div className="say">
        <h2 className="title-16">Indexing is under way</h2>
        <p>
          {active.length === 1 ? (active[0]?.name ?? 'The source') : `${active.length} sources`}{' '}
          will be ready soon. This page opens by itself when there is something to search.
        </p>
        <div className="buttons">
          <Link className="btn pri" href="/sources">
            Show progress
          </Link>
        </div>
      </div>
    );
  }
  return (
    <div className="say">
      <h2 className="title-16">Index something to search</h2>
      <p>
        Rankwise searches the repositories and documents you add. It needs one before it can answer.
      </p>
      <div className="buttons">
        <Link className="btn pri" href="/sources">
          Add a source
        </Link>
      </div>
    </div>
  );
}

const SUGGESTIONS = 3;

/** Offers real queries from the first query set. Without one there is nothing honest to suggest. */
export function BeforeFirstQuery({ onChange }: { onChange: Change }) {
  const [set, setSet] = useState<EvalSet | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    getFirstEvalSet(controller.signal).then(setSet, () => {
      // Suggestions are an extra. The page is complete without them.
    });
    return () => {
      controller.abort();
    };
  }, []);

  const queries = set ? pickQueries(set) : [];
  return (
    <div className="say wide">
      <h2 className="title-16">Search by name or by meaning</h2>
      {set && queries.length > 0 ? (
        <>
          <p>Try one of these from the {set.name} query set.</p>
          <div className="tries">
            {queries.map((query) => (
              <button
                key={query}
                className="btn"
                type="button"
                onClick={() => {
                  onChange({ q: query });
                }}
              >
                {query}
              </button>
            ))}
          </div>
        </>
      ) : (
        <p>Type the name of a function, or say in your own words what the code does.</p>
      )}
    </div>
  );
}

/** One query from each category first, because the two sides differ most between categories. */
function pickQueries({ queries }: EvalSet): string[] {
  const categories = new Set<string>();
  const firsts = queries.filter(({ category }) => {
    const isNew = !categories.has(category);
    categories.add(category);
    return isNew;
  });
  const texts = [...firsts, ...queries].map(({ query }) => query);
  return [...new Set(texts)].slice(0, SUGGESTIONS);
}

export function NoResults({ params, onChange }: { params: SearchParams; onChange: Change }) {
  const keyword = params.mode === 'keyword';
  let explanation = 'No source has chunks to compare with.';
  if (params.source !== null) explanation = 'The chosen source has no chunks to compare with.';
  if (keyword) {
    explanation =
      'Keyword search needs at least one of the words. Search by vector to find chunks with a similar meaning.';
  }
  return (
    <div className="say">
      <h2 className="title-16">
        {keyword ? 'No chunk contains' : 'Nothing to rank for'} “{params.q}”
      </h2>
      <p>{explanation}</p>
      <div className="buttons">
        {keyword && (
          <button
            className="btn pri"
            type="button"
            onClick={() => {
              onChange({ mode: 'vector' });
            }}
          >
            Search by vector
          </button>
        )}
        {params.source !== null && (
          <button
            className={keyword ? 'btn' : 'btn pri'}
            type="button"
            onClick={() => {
              onChange({ source: null });
            }}
          >
            Search all sources
          </button>
        )}
      </div>
    </div>
  );
}

interface SearchErrorProps {
  error: ApiError;
  params: SearchParams;
  onChange: Change;
  onRetry: () => void;
}

export function SearchError({ error, params, onChange, onRetry }: SearchErrorProps) {
  const embedderDown = error.code === 'embedder_unavailable' && params.mode !== 'keyword';
  return (
    <ErrorPanel
      title="The search did not run"
      message={
        embedderDown
          ? 'The embedding model is not responding, so the vector side has no query to compare. Keyword search does not need it.'
          : error.message
      }
      code={error.code}
    >
      {embedderDown && (
        <button
          className="btn pri"
          type="button"
          onClick={() => {
            onChange({ mode: 'keyword' });
          }}
        >
          Search by keyword
        </button>
      )}
      <button className={embedderDown ? 'btn' : 'btn pri'} type="button" onClick={onRetry}>
        Try again
      </button>
    </ErrorPanel>
  );
}

const ROWS = [
  [34, 88, 60],
  [46, 78, 52],
  [40, 84, 56],
];

/** Blank rows for a first search that takes long. */
export function FirstLoad({ label }: { label: string }) {
  return (
    <>
      <div className="summary">
        <h2>{label}</h2>
      </div>
      <div className="blanks" aria-hidden="true">
        {ROWS.map((widths) => (
          <div key={widths[0]}>
            <i />
            <div>
              {widths.map((width) => (
                <span key={width} style={{ width: `${width}%` }} />
              ))}
            </div>
          </div>
        ))}
      </div>
    </>
  );
}
