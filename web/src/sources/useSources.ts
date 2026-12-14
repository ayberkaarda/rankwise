import { useCallback, useEffect, useRef, useState } from 'react';

import { type ApiError, getSourceProgress, listSources, toApiError } from '../api/client';
import type { Source, SourceProgress } from '../api/schemas';

const POLL_MS = 1000;

type Details = Readonly<Record<string, SourceProgress>>;

export interface SourcesState {
  /** Null until the first answer. */
  sources: readonly Source[] | null;
  /** What only the status call knows: stage, progress, error and chunks by kind. */
  details: Details;
  /** The list could not be loaded. Cleared by the next successful load. */
  error: ApiError | null;
  /** A sentence for screen readers about the last source that finished or failed. */
  news: string;
  reload: () => Promise<void>;
  loadDetails: (id: string) => Promise<void>;
}

function isActive({ status }: { status: Source['status'] }): boolean {
  return status === 'queued' || status === 'running';
}

export function useSources(): SourcesState {
  const [sources, setSources] = useState<readonly Source[] | null>(null);
  const [details, setDetails] = useState<Details>({});
  const [error, setError] = useState<ApiError | null>(null);
  const [news, setNews] = useState('');
  const lifetime = useRef<AbortController>(null);

  const loadDetails = useCallback(async (id: string) => {
    const signal = lifetime.current?.signal;
    if (!signal) return;
    const progress = await getSourceProgress(id, signal);
    setDetails((previous) => ({ ...previous, [id]: progress }));
  }, []);

  const reload = useCallback(async () => {
    const signal = lifetime.current?.signal;
    if (!signal) return;
    try {
      const next = await listSources(signal);
      setSources(next);
      setError(null);
      // The list says that a source failed but not why.
      const failed = next.filter(({ status }) => status === 'failed');
      await Promise.allSettled(failed.map(({ id }) => loadDetails(id)));
    } catch (reason) {
      if (!signal.aborted) setError(toApiError(reason));
    }
  }, [loadDetails]);

  useEffect(() => {
    const controller = new AbortController();
    lifetime.current = controller;
    void reload();
    return () => {
      controller.abort();
    };
  }, [reload]);

  // Changes only when a source starts or stops being worked on, so polling is not restarted each time.
  const activeIds = (sources ?? [])
    .filter(isActive)
    .map(({ id }) => id)
    .join(' ');

  useEffect(() => {
    if (!activeIds) return;
    const controller = new AbortController();
    const { signal } = controller;
    const stopped = () => signal.aborted;
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function poll() {
      const answers = await Promise.allSettled(
        activeIds.split(' ').map((id) => getSourceProgress(id, signal)),
      );
      if (stopped()) return;
      // One missed answer is not worth a message. The next round follows in a second.
      const progress = answers.flatMap((answer) =>
        answer.status === 'fulfilled' ? [answer.value] : [],
      );
      const byId = new Map(progress.map((entry) => [entry.id, entry]));
      setDetails((previous) => ({ ...previous, ...Object.fromEntries(byId) }));

      if (progress.some((entry) => !isActive(entry))) {
        // The list has the final chunk count, the languages and the commit.
        await reload();
        if (stopped()) return;
        const failed = progress.filter(({ status }) => status === 'failed').length;
        setNews(failed > 0 ? 'Indexing failed for a source.' : 'A source is ready to search.');
      } else {
        setSources(
          (previous) =>
            previous?.map((source) => ({
              ...source,
              status: byId.get(source.id)?.status ?? source.status,
            })) ?? null,
        );
      }
      timer = setTimeout(() => void poll(), POLL_MS);
    }

    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [activeIds, reload]);

  return { sources, details, error, news, reload, loadDetails };
}
