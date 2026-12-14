import { useMemo } from 'react';

import type { SearchResult } from '../../api/schemas';
import { excerptRange, lineRanges, normaliseSpans } from './segments';

/** The lines of a chunk, its matches, and the part that is shown before "Show all". */
export function useExcerpt({ text, explain }: SearchResult, limit: number) {
  const { matched_spans: spans } = explain;
  return useMemo(() => {
    const lines = lineRanges(text);
    const matches = normaliseSpans(spans, text);
    return { lines, matches, excerpt: excerptRange(text, lines, matches, limit) };
  }, [text, spans, limit]);
}
