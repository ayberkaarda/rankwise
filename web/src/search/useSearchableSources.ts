import { useEffect, useState } from 'react';

import { listSources } from '../api/client';
import type { Source } from '../api/schemas';

const POLL_MS = 3000;

/**
 * All sources, or null until they are known. While nothing is ready but something is being indexed, the
 * list is read again, so the page opens up by itself when the first source is done.
 */
export function useSearchableSources(): Source[] | null {
  const [sources, setSources] = useState<Source[] | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function load() {
      try {
        const next = await listSources(controller.signal);
        setSources(next);
        const ready = next.some(({ status }) => status === 'ready');
        const active = next.some(({ status }) => status === 'queued' || status === 'running');
        if (!ready && active) timer = setTimeout(() => void load(), POLL_MS);
      } catch {
        // Searching works without the list. Only the choice of a source is missing then, and a server
        // that is down shows up in the search itself.
      }
    }

    void load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, []);

  return sources;
}
