import type { SearchResponse, SearchResult } from '../api/schemas';
import { QUERY } from './corpus';
import { searchResponse } from './mockApi';

export function respond(query: Record<string, string> = {}): SearchResponse {
  return searchResponse(new URLSearchParams({ q: QUERY, ...query }));
}

type Sides = Partial<Pick<SearchResult['explain'], 'keyword' | 'vector' | 'matched_terms'>>;

/** One fused result that was found by exactly these sides. */
export function resultWith({
  keyword = null,
  vector = null,
  matched_terms = [],
}: Sides): SearchResult {
  const [base] = respond().results;
  if (!base) throw new Error('the mock corpus is empty');
  const fused = (keyword?.contribution ?? 0) + (vector?.contribution ?? 0);
  return {
    ...base,
    score: fused,
    explain: { keyword, vector, fused_score: fused, matched_terms, matched_spans: [] },
  };
}

export function find(response: SearchResponse, symbol: string): SearchResult {
  const result = response.results.find((candidate) => candidate.symbol === symbol);
  if (!result) throw new Error(`${symbol} is not in the response`);
  return result;
}
