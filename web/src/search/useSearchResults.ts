import { type RefObject, useEffect, useRef, useState } from 'react';

import { type ApiError, search, toApiError } from '../api/client';
import type { SearchResponse } from '../api/schemas';
import { resultId } from './describe';
import { requestKey, type SearchParams } from './params';

/**
 * How the next search was asked for. A drag of the balance slider runs several searches that count as
 * one change: nothing moves until it ends, and "was 8" compares with the order before the drag.
 */
export interface Gesture {
  drag: number | null;
  live: boolean;
}

export const NO_GESTURE: Gesture = { drag: null, live: false };

export interface Ranking {
  response: SearchResponse;
  /** Result id to rank before the last change of settings. Empty after a new query. */
  previousRanks: ReadonlyMap<string, number>;
  animate: boolean;
}

interface Settled {
  key: string;
  drag: number | null;
  ranking: Ranking | null;
  error: ApiError | null;
}

export interface SearchResults {
  /** The last answer. It stays while the next one is on its way. */
  ranking: Ranking | null;
  error: ApiError | null;
  pending: boolean;
  retry: () => void;
}

const NO_RANKS: ReadonlyMap<string, number> = new Map();

function ranksOf(response: SearchResponse): ReadonlyMap<string, number> {
  return new Map(response.results.map((result) => [resultId(result), result.rank]));
}

function baseline(previous: Settled | null, next: SearchResponse, drag: number | null) {
  if (previous?.ranking?.response.query !== next.query) return NO_RANKS;
  if (drag !== null && previous.drag === drag) return previous.ranking.previousRanks;
  return ranksOf(previous.ranking.response);
}

export function useSearchResults(
  params: SearchParams,
  gestureRef: RefObject<Gesture>,
  onBeforeUpdate: () => void,
): SearchResults {
  const [settled, setSettled] = useState<Settled | null>(null);
  const [attempt, setAttempt] = useState(0);
  const latest = useRef({ params, onBeforeUpdate });
  useEffect(() => {
    latest.current = { params, onBeforeUpdate };
  });

  const key = params.q ? `${attempt} ${requestKey(params)}` : null;

  useEffect(() => {
    if (key === null) return;
    const controller = new AbortController();
    const { drag, live } = gestureRef.current;
    gestureRef.current = NO_GESTURE;
    search(latest.current.params, controller.signal).then(
      (response) => {
        if (controller.signal.aborted) return;
        latest.current.onBeforeUpdate();
        setSettled((previous) => ({
          key,
          drag,
          ranking: { response, previousRanks: baseline(previous, response, drag), animate: !live },
          error: null,
        }));
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setSettled({ key, drag, ranking: null, error: toApiError(error) });
      },
    );
    return () => {
      controller.abort();
    };
  }, [key, gestureRef]);

  return {
    ranking: key === null ? null : (settled?.ranking ?? null),
    error: key === null ? null : (settled?.error ?? null),
    pending: key !== null && settled?.key !== key,
    retry: () => {
      setAttempt((count) => count + 1);
    },
  };
}
