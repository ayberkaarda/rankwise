import { useEffect, useMemo, useRef, useState } from 'react';
import { useLocation } from 'wouter';
// The router's own version decodes the string once, and reading the parameters would do it again.
import { useSearch } from 'wouter/use-browser-location';

import type { SearchResponse } from '../api/schemas';
import { plural, sharePercent } from '../lib/format';
import { useDelayed } from '../lib/useDelayed';
import { scaleNote, scaleOf } from './explain';
import { parseParams, searchHref, type SearchParams } from './params';
import { Rail } from './Rail';
import { RerankMotion } from './rerankMotion';
import { ResultList } from './ResultList';
import { SearchControls } from './SearchControls';
import { BeforeFirstQuery, FirstLoad, NoResults, NothingIndexed, SearchError } from './states';
import { useSearchableSources } from './useSearchableSources';
import { type Gesture, NO_GESTURE, useSearchResults } from './useSearchResults';

export function SearchPage() {
  const query = useSearch();
  const [, navigate] = useLocation();
  const params = useMemo(() => parseParams(query), [query]);
  const sources = useSearchableSources();
  // A source keeps its chunks while it is updated and after a failed update, whatever its status is.
  const searchable = useMemo(
    () => sources?.filter(({ chunk_count: chunks }) => chunks > 0) ?? [],
    [sources],
  );

  const gestureRef = useRef<Gesture>(NO_GESTURE);
  const lastDrag = useRef<number | null>(null);
  const [motion] = useState(() => new RerankMotion());
  const { ranking, error, pending, retry } = useSearchResults(params, gestureRef, motion.capture);
  const slow = useDelayed(pending);
  const [active, setActive] = useState<string | null>(null);

  useEffect(() => {
    document.title = params.q ? `${params.q} - Rankwise` : 'Rankwise';
  }, [params.q]);

  function change(next: Partial<SearchParams>, gesture: Gesture = NO_GESTURE) {
    gestureRef.current = gesture;
    // Every change is a step in the history. The searches during one drag of the slider share theirs.
    const sameDrag = gesture.drag !== null && gesture.drag === lastDrag.current;
    lastDrag.current = gesture.drag;
    navigate(searchHref({ ...params, ...next }), { replace: sameDrag });
  }

  let body = null;
  let announcement = '';
  if (sources !== null && searchable.length === 0) {
    body = <NothingIndexed sources={sources} />;
  } else if (!params.q) {
    body = <BeforeFirstQuery onChange={change} />;
  } else if (error && !pending) {
    body = <SearchError error={error} params={params} onChange={change} onRetry={retry} />;
  } else if (ranking && (ranking.response.results.length > 0 || !pending)) {
    // An empty answer stands only for its own query, so it does not stay for the next one.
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
    const label =
      searchable.length > 0 ? `Searching ${plural(searchable.length, 'source')}` : 'Searching';
    announcement = label;
    body = <FirstLoad label={label} />;
  }

  return (
    <>
      <h1 className="vh">Search</h1>
      <SearchControls params={params} sources={searchable} onChange={change} />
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
function describe(response: SearchResponse): string {
  const { results, query, mode, fusion } = response;
  const count = results.length === 0 ? 'No results' : plural(results.length, 'result');
  let how: string = mode;
  if (fusion === 'rrf') how = 'RRF';
  if (response.fusion === 'weighted') {
    how = `weighted fusion, vector ${sharePercent(response.alpha)}`;
  }
  return `${count} for ${query}, ranked by ${how}`;
}
