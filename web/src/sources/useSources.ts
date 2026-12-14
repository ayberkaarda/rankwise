import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiError, getSourceProgress, listSources, toApiError } from '../api/client';
import type { Source, SourceProgress } from '../api/schemas';
import { poll } from '../lib/poll';

const POLL_MS = 1000;

type Details = Readonly<Record<string, SourceProgress>>;

/** Something to tell screen readers. A new id announces the same words again. */
export interface News {
  id: number;
  text: string;
}

export interface SourcesState {
  /** Null until the first answer. */
  sources: readonly Source[] | null;
  /** What only the status call knows: stage, progress, error and chunks by kind. */
  details: Details;
  /** The list could not be loaded. Cleared by the next successful load. */
  error: ApiError | null;
  news: News;
  announce: (text: string) => void;
  reload: () => Promise<void>;
  loadDetails: (id: string) => Promise<void>;
}

function isActive({ status }: { status: Source['status'] }): boolean {
  return status === 'queued' || status === 'running';
}

/** One sentence for each source that was being indexed before and no longer is. */
function outcomes(before: readonly Source[], after: readonly Source[]): string[] {
  const wasActive = new Set(before.filter(isActive).map(({ id }) => id));
  return after.flatMap(({ id, name, status }) => {
    if (!wasActive.has(id)) return [];
    if (status === 'ready') return [`${name} is ready to search.`];
    return status === 'failed' ? [`Indexing ${name} failed.`] : [];
  });
}

export function useSources(): SourcesState {
  const [sources, setSources] = useState<readonly Source[] | null>(null);
  const [details, setDetails] = useState<Details>({});
  const [error, setError] = useState<ApiError | null>(null);
  const [news, setNews] = useState<News>({ id: 0, text: '' });
  const lifetime = useRef<AbortController>(null);
  const loading = useRef<AbortController>(null);
  const listed = useRef<readonly Source[]>([]);
  const detailed = useRef(new Set<string>());

  const announce = useCallback((text: string) => {
    setNews(({ id }) => ({ id: id + 1, text }));
  }, []);

  const loadDetails = useCallback(async (id: string) => {
    const signal = lifetime.current?.signal;
    if (!signal) return;
    const progress = await getSourceProgress(id, signal);
    setDetails((previous) => ({ ...previous, [id]: progress }));
  }, []);

  const reload = useCallback(async () => {
    if (!lifetime.current) return;
    // Only the newest call counts. An older answer could bring back a list from before a change.
    loading.current?.abort();
    const controller = new AbortController();
    loading.current = controller;
    const { signal } = controller;
    try {
      const next = await listSources(signal);
      const done = outcomes(listed.current, next);
      listed.current = next;
      setSources(next);
      setError(null);
      if (done.length > 0) setNews(({ id }) => ({ id: id + 1, text: done.join(' ') }));
      // The list does not say why a source failed or that a ready one is incomplete. A ready source
      // changes only with its next indexing, so it is asked once for each.
      const settled = next.filter(({ status }) => status === 'ready' || status === 'failed');
      await Promise.allSettled(
        settled.map(async ({ id, status, ingested_at: ingestedAt }) => {
          const version = `${id} ${ingestedAt ?? ''}`;
          if (status === 'ready' && detailed.current.has(version)) return;
          await loadDetails(id);
          if (status === 'ready') detailed.current.add(version);
        }),
      );
    } catch (reason) {
      if (!signal.aborted) setError(toApiError(reason));
    }
  }, [loadDetails]);

  useEffect(() => {
    const controller = new AbortController();
    lifetime.current = controller;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- state changes only after the answer
    void reload();
    return () => {
      controller.abort();
      loading.current?.abort();
    };
  }, [reload]);

  // Changes only when a source starts or stops being worked on, so polling is not restarted each time.
  const activeIds = (sources ?? [])
    .filter(isActive)
    .map(({ id }) => id)
    .join(' ');

  useEffect(() => {
    if (!activeIds) return;
    return poll(POLL_MS, async (signal) => {
      const answers = await Promise.allSettled(
        activeIds.split(' ').map((id) => getSourceProgress(id, signal)),
      );
      signal.throwIfAborted();
      const progress = answers.flatMap((answer) =>
        answer.status === 'fulfilled' ? [answer.value] : [],
      );
      const failures = answers.flatMap((answer) =>
        answer.status === 'rejected' ? [toApiError(answer.reason)] : [],
      );
      const byId = new Map(progress.map((entry) => [entry.id, entry]));
      setDetails((previous) => ({ ...previous, ...Object.fromEntries(byId) }));

      const gone = failures.some(({ status }) => status === 404);
      if (gone || progress.some((entry) => !isActive(entry))) {
        // The list has the final chunk count, the languages and the commit, and no deleted source.
        await reload();
      } else {
        const update = (list: readonly Source[]) =>
          list.map((source) => ({
            ...source,
            status: byId.get(source.id)?.status ?? source.status,
          }));
        listed.current = update(listed.current);
        setSources((previous) => previous && update(previous));
      }
      // With no answer at all, the pause grows.
      if (progress.length === 0) throw failures[0] ?? new ApiError('unexpected_error', 'No answer');
      return true;
    });
  }, [activeIds, reload]);

  return { sources, details, error, news, announce, reload, loadDetails };
}
