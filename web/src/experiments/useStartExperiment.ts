import { useEffect, useRef, useState } from 'react';
import { useLocation } from 'wouter';

import { type ApiError, type NewExperiment, startExperiment, toApiError } from '../api/client';

/**
 * Start an experiment and open it. The server finishes what was sent, but its answer only moves a reader
 * who is still on the page that sent it.
 */
export function useStartExperiment() {
  const [, navigate] = useLocation();
  const isHere = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  useEffect(() => {
    isHere.current = true;
    return () => {
      isHere.current = false;
    };
  }, []);

  /** Resolves to the reason when the server refused, and to null otherwise. */
  async function start(experiment: NewExperiment): Promise<ApiError | null> {
    if (busy) return null;
    setBusy(true);
    setError(null);
    try {
      const id = await startExperiment(experiment);
      if (isHere.current) navigate(`/experiments/${encodeURIComponent(id)}`);
      return null;
    } catch (reason) {
      // A page that is hidden while somebody signs in again keeps its form, so it must not stay busy.
      const problem = toApiError(reason);
      setError(problem);
      setBusy(false);
      return isHere.current ? problem : null;
    }
  }

  return { busy, error, start };
}
