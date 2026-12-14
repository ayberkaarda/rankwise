import { useEffect, useState } from 'react';

import { listSources } from '../api/client';
import type { Source } from '../api/schemas';
import { poll } from '../lib/poll';

const POLL_MS = 3000;

/**
 * All sources, or null until they are known. The list is read again while a source is being indexed, so
 * the page opens by itself when the first one is done and every later one becomes a choice.
 */
export function useSearchableSources(): Source[] | null {
  const [sources, setSources] = useState<Source[] | null>(null);

  useEffect(
    () =>
      // Searching works without the list. Only the choice of a source is missing then, and a server that
      // is down shows up in the search itself.
      poll(POLL_MS, async (signal) => {
        const next = await listSources(signal);
        setSources(next);
        return next.some(({ status }) => status === 'queued' || status === 'running');
      }),
    [],
  );

  return sources;
}
