import { useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useSearch } from 'wouter';

import type { SearchResponse } from '../api/schemas';
import { plural } from '../lib/format';
import { useDelayed } from '../lib/useDelayed';
import { scaleNote, scaleOf } from './explain';
import { parseParams, searchHref, type SearchParams } from './params';
import { Rail } from './Rail';
import { RerankMotion } from './rerankMotion';
import { ResultList } from './ResultList';
import { SearchControls } from './SearchControls';
import { loadTokenizer } from './snippet/useTokens';
import { BeforeFirstQuery, FirstLoad, NoResults, NothingIndexed, SearchError } from './states';
import { useSearchableSources } from './useSearchableSources';
import { type Gesture, NO_GESTURE, useSearchResults } from './useSearchResults';

export function SearchPage() {
  const query = useSearch();
  const [, navigate] = useLocation();
  const params = useMemo(() => parseParams(query), [query]);
  const sources = useSearchableSources();
  const ready = useMemo(() => sources?.filter(({ status }) => status === 'ready') ?? [], [sources]);

  const gestureRef = useRef<Gesture>(NO_GESTURE);
  const [motion] = useState(() => new RerankMotion());
  const { ranking, error, pending, retry } = useSearchResults(params, gestureRef, motion.capture);
  const slow = useDelayed(pending);
  const [active, setActive] = useState<string | null>(null);

  useEffect(() => {
    document.title = params.q ? `${params.q} - Rankwise` : 'Rankwise';
  }, [params.q]);

  useEffect(() => {
    void loadTokenizer();
  }, []);

  function change(next: Partial<SearchParams>, gesture: Gesture = NO_GESTURE) {
    gestureRef.current = gesture;
    // The slider replaces the address, so that a drag does not bury the page before it in the history.
    navigate(searchHref({ ...params, ...next }), { replace: gesture.drag !== null });
  }

  let body = null;
  let announcement = '';
  if (sources !== null && ready.length === 0) {
    body = <NothingIndexed sources={sources} />;
  } else if (!params.q) {
    body = <BeforeFirstQuery onChange={change} />;
  } else if (error && !slow) {
    body = <SearchError error={error} params={params} onChange={change} onRetry={retry} />;
  } else if (ranking) {
    const { response } = ranking;
    const waiting = response.query === params.q ? 'Ranking again' : 'Searching';
    announcement = slow ? waiting : describe(response);
    // While the slider is dragged, bars and lines follow at once. They move only for a finished change.
    const still = !ranking.animate || undefined;
    body =
      response.results.length > 0 ? (
        <div className="two" aria-busy={pending} data-still={still}>
          <section aria-label="Results">
            <div className="summary">
              <h2>{slow ? waiting : plural(response.results.length, 'result')}</h2>
              <p className="small dim">{scaleNote(scaleOf(response))}</p>
            </div>
            <div className={slow ? 'stale' : undefined}>
              <ResultList ranking={ranking} motion={motion} onActivate={setActive} />
            </div>
          </section>
          <Rail response={response} active={active} onActivate={setActive} />
        </div>
      ) : (
        <NoResults params={params} onChange={change} />
      );
  } else if (slow) {
    const label = ready.length > 0 ? `Searching ${plural(ready.length, 'source')}` : 'Searching';
    announcement = label;
    body = <FirstLoad label={label} />;
  }

  return (
    <>
      <h1 className="vh">Search</h1>
      <SearchControls params={params} sources={ready} onChange={change} />
      <p className="vh" role="status">
        {announcement}
      </p>
      <div className="wrap results" id="results" tabIndex={-1}>
        {body}
      </div>
    </>
  );
}

/** Names the settings too, so that a new order is announced even when the count stays the same. */
function describe({ results, query, mode, fusion, alpha }: SearchResponse): string {
  const count = results.length === 0 ? 'No results' : plural(results.length, 'result');
  let how: string = mode;
  if (fusion === 'rrf') how = 'RRF';
  if (fusion === 'weighted') {
    how = `weighted fusion, vector ${Math.round((alpha ?? 0.5) * 100)}%`;
  }
  return `${count} for ${query}, ranked by ${how}`;
}
