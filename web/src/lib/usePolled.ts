import { useEffect, useRef, useState } from 'react';

import { type ApiError, toApiError } from '../api/client';
import { poll } from './poll';

export interface Polled<Value> {
  /** The last answer. It stays while a later request fails. */
  value: Value | null;
  error: ApiError | null;
  retry: () => void;
}

/**
 * Load a value and load it again while `isActive` says that it will still change. `load` must keep its
 * identity between renders, because a new one starts over.
 */
export function usePolled<Value>(
  pauseMs: number,
  load: (signal: AbortSignal) => Promise<Value>,
  isActive: (value: Value) => boolean,
): Polled<Value> {
  const [value, setValue] = useState<Value | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [attempt, setAttempt] = useState(0);
  const active = useRef(isActive);
  useEffect(() => {
    active.current = isActive;
  });

  useEffect(
    () =>
      poll(pauseMs, async (signal) => {
        try {
          const next = await load(signal);
          setValue(() => next);
          setError(null);
          return active.current(next);
        } catch (reason) {
          if (signal.aborted) return false;
          const problem = toApiError(reason);
          setError(problem);
          // What is not there will not appear. Everything else is worth another try.
          if (problem.status === 404) return false;
          throw reason;
        }
      }),
    [pauseMs, load, attempt],
  );

  return {
    value,
    error,
    retry: () => {
      setError(null);
      setAttempt((count) => count + 1);
    },
  };
}
